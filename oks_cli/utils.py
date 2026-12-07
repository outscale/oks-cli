import click
import os
import subprocess
import logging
import requests
from urllib.parse import urljoin, urlencode
import re
import yaml
import json
import pathlib
import traceback
import time
from datetime import datetime, timedelta, timezone
import OpenSSL
import shutil
import prettytable
import dateutil.parser
import human_readable
import base64
import sys
import hmac
import hashlib

from click.shell_completion import CompletionItem


def get_config_path():
    CONFIG_FOLDER = os.path.expanduser('~/.oks_cli')
    if not os.path.exists(CONFIG_FOLDER):
        os.makedirs(CONFIG_FOLDER)

    PROFILE_FILE = f"{CONFIG_FOLDER}/config.json"
    return CONFIG_FOLDER, PROFILE_FILE

DEFAULT_API_URL = "https://api.{region}.oks.outscale.com/api/v2/"

class JSONClickException(click.ClickException):
    def show(self, file=None):
        click.echo(self.message, file=file)

class _LiteralStr(str): pass

yaml.add_representer(_LiteralStr, lambda dumper, data: dumper.represent_scalar('tag:yaml.org,2002:str', data, style='|'))

def find_response_object(data):
    """Extract the main object from the API response payload."""
    response = data.json()

    if isinstance(response, dict):
        keys = list(response.keys())
        keys.remove("ResponseContext")
        
        key = keys.pop()
        if key == "Cluster":
            return response["Cluster"]
        elif key == "Clusters":
            return response["Clusters"]
        elif key == "Project":
            return response["Project"]
        elif key == "Projects":
            return response["Projects"]
        elif key == "detail":
            return {"Details": response["detail"]}
        elif key == "Details":
            return {"Details": response["Details"]}
        elif key == "ControlPlanes":
            return response["ControlPlanes"]
        elif key == "Versions":
            return response["Versions"]
        elif key == "CPSubregions":
            return response["CPSubregions"]
        elif key == "Template":
            return response["Template"]
        elif key == "Quotas":
            return response["Quotas"]
        elif key == "Snapshots":
            return response["Snapshots"]
        elif key == "PublicIps":
            return response["PublicIps"]
        elif key == "IP":
            return response["IP"]
        elif key == "Nets":
            return response["Nets"]
        elif key == "EimUsers":
            return response["EimUsers"]
        elif key == "EimUser":
            return response["EimUser"]
        elif key == "AdmissionPlugins":
            return response["AdmissionPlugins"]
        elif key == "Data":
            return response
        elif key == "EimUserTypes":
            return response["EimUserTypes"]

    raise click.ClickException("The API response format is incorrect.")

def do_request(method, path, *args, **kwargs):
    """Perform an HTTP request to the API with authentication and error handling."""
    api_url = os.environ.get("OKS_ENDPOINT")

    logging.debug("method: %s path: %s args: %s kwargs: %s", method, path, args, kwargs)

    url = urljoin(api_url, path)

    headers = build_headers()

    kwargs.setdefault('headers', {}).update(headers)

    logging.debug("request headers: %s", kwargs['headers'])

    logging.info("%s request %s?%s", method, url,
                 urlencode(kwargs.get('params', {})))

    retries = int(os.getenv('OKS_RETRIES', 3)) if method.upper() == "GET" else 1
    backoff = 1

    for attempt in range(1, retries + 1):
        try:
            data = requests.request(method, url, *args, **kwargs)
            logging.info("response %s %s %s...", data.status_code,
                        data.reason, data.text[:50])
            data.raise_for_status()
            save_tokens(data.headers)
            save_request_sigv4_token(kwargs['headers'])
            obj = find_response_object(data)
            return obj
        except requests.exceptions.HTTPError as err:
            otp_response = handle_otp_error(err, method, path, args, kwargs)
            if otp_response is not None:
                return otp_response

            if os.environ.get("OKS_OTP_CODE") is not None:
                raise JSONClickException(err.response.text)

            jwt_response = handle_jwt_error(err, method, path, args, kwargs)
            if jwt_response is not None:
                return jwt_response

            sigv4_response = handle_sigv4_error(err, method, path, args, kwargs)
            if sigv4_response is not None:
                return sigv4_response

            if attempt < retries and method.upper() == "GET":
                logging.info("GET failed (attempt %s/%s), retrying in %s sec...", attempt, retries, backoff)
                time.sleep(backoff)
                backoff *= 2  # exponential backoff
                continue

            logging.debug(traceback.format_stack(limit = 4))
            raise JSONClickException(err.response.text)

        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as err:
            errors = {"Error": f"Failed to reach the endpoint {url} ({err.__class__.__name__})"}
            raise JSONClickException(json.dumps(errors))

def sign(key, msg):
    """Generate HMAC-SHA256 signature of a message using a secret key."""
    return hmac.new(key, msg.encode('utf-8'), hashlib.sha256).digest()

def get_signature_key(key, date_stamp, region_name, service_name):
    """Derive AWS4 signature key using the secret access key and request details."""
    k_date = sign(('AWS4' + key).encode('utf-8'), date_stamp)
    k_region = sign(k_date, region_name)
    k_service = sign(k_region, service_name)
    k_signing = sign(k_service, 'aws4_request')
    return k_signing

def hash_sha256(message):
    """Return the SHA-256 hash (hex) of the input message."""
    return hashlib.sha256(message.encode('utf-8')).hexdigest()

def create_string_to_sign(amz_date, credential_scope, canonical_request_hash):
    """Build the AWS4 'String to Sign' from request metadata and canonical request hash."""
    return f"AWS4-HMAC-SHA256\n{amz_date}\n{credential_scope}\n{canonical_request_hash}"

def generate_aws4_signature(sk, region, service, amz_date, method, canonical_uri, headers, payload=''):
    """
    Generate AWS Signature Version 4 for a request.

    All entries of `headers` (lowercase name -> value) are signed.
    Returns the hex signature.
    """
    canonical_querystring = ""
    payload_hash = hash_sha256(payload)
    signed_header_names = sorted(headers)
    canonical_headers = "".join(f"{name}:{headers[name]}\n" for name in signed_header_names)
    signed_headers = ";".join(signed_header_names)

    canonical_request = f"{method}\n{canonical_uri}\n{canonical_querystring}\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
    canonical_request_hash = hash_sha256(canonical_request)

    date_stamp = amz_date[:8]
    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = create_string_to_sign(amz_date, credential_scope, canonical_request_hash)

    signing_key = get_signature_key(sk, date_stamp, region, service)
    return hmac.new(signing_key, string_to_sign.encode('utf-8'), hashlib.sha256).hexdigest()

def generate_eim_get_user_signature(sk, region, amz_date, extra_headers=None):
    """Generate AWS4 signature for an OUTSCALE EIM GetUser request."""
    # The verifier must replay this exact body, its hash is part of the signature
    body = "Version=2010-05-08&Action=GetUser"
    return generate_aws4_signature(sk, region, "eim", amz_date, "POST", "/", {
        "host": f"eim.{region}.outscale.com",
        "x-amz-date": amz_date,
        **(extra_headers or {}),
    }, payload=body)

def signed_url_headers(url):
    OKS_URL_HEADER = "x-oks-target"
    """Return the extra signed headers binding a token to `url`, if any."""
    return {OKS_URL_HEADER: url.strip()} if url else {}

def encode_signed_requests_token(prefix, signed_requests):
    """Pack signed request data into a prefixed base64-encoded JSON token."""
    return prefix + base64.b64encode(json.dumps(signed_requests).encode('utf-8')).decode('utf-8')

def build_signed_requests_token(ak, sk, region, url=None):
    """
    Sign an EIM GetUser request with ak/sk.

    When `url` is set, it is signed into the request as the X-OKS-Target header.
    Returns the signature packed into an oks-sigv4-v2 token.
    """
    amz_date = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')

    return encode_signed_requests_token("oks-sigv4-v2.", {
        "AccessKey": ak,
        "AmzDate": amz_date,
        "Region": region,
        "Signature": generate_eim_get_user_signature(sk, region, amz_date, signed_url_headers(url)),
    })

def build_headers():
    """Build HTTP headers for API requests based on environment authentication settings."""
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json"
    }

    if os.getenv("OKS_OTP_CODE"):
        headers["X-OTP-Code"] =  os.getenv("OKS_OTP_CODE")

    if os.getenv("OKS_DEV_HEADER"):
        for header in os.getenv("OKS_DEV_HEADER").split(','):
            _h, _, _n = header.partition('=')
            if _h and _n:
                headers[_h.strip()] = _n.strip() 

    if os.getenv("OKS_PROFILE_TYPE") == "signature":
        access_key = os.getenv("OKS_ACCESS_KEY")
        secret_key = os.getenv("OKS_SECRET_KEY")
        region = os.getenv("OKS_REGION")
        if not access_key or not secret_key:
            raise click.ClickException("access_key and secret_key are required in the signature profile")
        if not region:
            raise click.ClickException("region_name is required in the signature profile")

        token = get_sigv4_token(access_key, region)
        if token:
            logging.info("using cached sigv4 token")
        else:
            token = build_signed_requests_token(access_key, secret_key, region)
        headers["Authorization"] = f"Bearer {token}"
    elif is_jwt_enabled() and is_tokens_valid():
        headers["AccessToken"] = get_token('access_token')
        headers["RefreshToken"] = get_token('refresh_token')
    elif os.getenv("OKS_ACCESS_KEY") and os.getenv("OKS_SECRET_KEY"):
        headers["AccessKey"] = os.getenv("OKS_ACCESS_KEY")
        headers["SecretKey"] = os.getenv("OKS_SECRET_KEY")
    elif os.getenv("OKS_USERNAME") and os.getenv("OKS_PASSWORD"):
        username = os.getenv("OKS_USERNAME")
        password = os.getenv("OKS_PASSWORD")
        user_pass = f"{username}:{password}"
        user_pass_bytes = user_pass.encode('utf-8')
        encoded_user_pass = base64.b64encode(user_pass_bytes).decode('utf-8')

        headers["Authorization"] = f"Basic {encoded_user_pass}"
    else:
        raise click.ClickException("No authentication profiles were found. Please set a user profile to proceed")

    return headers

def _convert_multiline(obj):
    """Recursively convert multiline strings"""
    if isinstance(obj, dict):
        return {k: _convert_multiline(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_convert_multiline(i) for i in obj]
    if isinstance(obj, str) and '\n' in obj:
        return _LiteralStr(obj)
    return obj

def print_output(data, output_fromat):
    """Print data in the specified format: JSON, YAML, or silent."""
    output_data = json.dumps(data, indent=4)

    if output_fromat == "yaml":
        output_data = yaml.dump(_convert_multiline(data), sort_keys=False)

    elif output_fromat == "silent":
        return

    click.echo(output_data)

def print_table(data, table_fields, align="l", style=None):
    """Print API returned data as table
    data: list of dict containing data
    table_fields: List of 2 elements list. First element is the table field name, second element is the corresponding dict key in data
    align: Columns alignment (l,r,c)
    style: Table format other style
    """
    table = prettytable.PrettyTable()
    table.align = align
    if style and isinstance(style, prettytable.TableStyle):
        table.set_style(style)
    fields = []
    values = []

    for d in table_fields:
        fields.append(d[0])
        values.append(d[1])

    table.field_names = fields

    for d in data:
        table.add_row([d[v] if v in d else "" for v in values])
    click.echo(table)

def handle_otp_error(err, method, path, args, kwargs):
    """Handle OTP authentication error by prompting the user and retrying the request."""
    try:
        response_body = json.loads(err.response.text)
        if response_body.get("otp_required"):
            otp_code = click.prompt('Enter your OTP code', type=int)
            os.environ["OKS_OTP_CODE"] = str(otp_code)

            logging.info("Retrying request with user-provided OTP...")
            return do_request(method, path, *args, **kwargs)

    except JSONClickException:
        raise
    except Exception:
        return None

def handle_jwt_error(err, method, path, args, kwargs):
    """Handle invalid JWT errors by removing tokens and retrying the request."""
    try:
        response_body = json.loads(err.response.text)
        if response_body.get("message") == "Unauthorized: Invalid JWT.":
            remove_jwt_token('access_token')
            remove_jwt_token('refresh_token')

            headers = kwargs.get("headers", {})
            headers.pop("AccessToken", None)
            headers.pop("RefreshToken", None)

            return do_request(method, path, *args, **kwargs)
    except Exception:
        return None

def handle_sigv4_error(err, method, path, args, kwargs):
    """Handle a rejected cached SigV4 token by removing it and retrying with a fresh one."""
    try:
        response_body = json.loads(err.response.text)
        # fresh tokens are cached only after a successful response, so this retries once
        if response_body.get("message") == "Unauthorized: Invalid SigV4 token." \
                and remove_sigv4_token():
            kwargs.get("headers", {}).pop("Authorization", None)
            return do_request(method, path, *args, **kwargs)
    except JSONClickException:
        raise
    except Exception:
        return None


# TODO: Introduce `find_project_by_name` into `find_project_by_id` method for merging
def find_project_by_name(project_name):
    """Retrieve the project data by name or use the default project if no name is provided."""
    if not project_name:
        project_id = get_project_id()
        if not project_id:
            raise click.BadParameter("--project-name must be specified, or a default project must be set")
    else:
        data = do_request("GET", 'projects', params={"name": project_name})
        if len(data) != 1:
            errors = {"Error": f"{len(data)} projects found by name: {project_name}"}
            raise JSONClickException(json.dumps(errors))
        project = data.pop()

    return project

def find_project_id_by_name(project_name):
    """Retrieve the project ID by name or use the default project if no name is provided."""
    if not project_name:
        project_id = get_project_id()
        if not project_id:
            raise click.BadParameter("--project-name must be specified, or a default project must be set")
    else:
        data = do_request("GET", 'projects', params={"name": project_name})
        if len(data) != 1:
            errors = {"Error": f"{len(data)} projects found by name: {project_name}"}
            raise JSONClickException(json.dumps(errors))
        project_id = data.pop()['id']

    return project_id

def find_cluster_id_by_name(project_id, cluster_name):
    """Retrieve the cluster ID by name within a given project, or use the default cluster if none is provided."""
    if not cluster_name:
        cluster_id = get_cluster_id()
        errors = {"Error": "--cluster-name must be specified, or a default cluster must be set"}

        if not cluster_id:
            raise JSONClickException(json.dumps(errors))

        cluster = do_request("GET", f'clusters/{cluster_id}')
        if cluster['project_id'] != project_id:
            raise JSONClickException(json.dumps(errors))
    else:
        data = do_request("GET", 'clusters', params={"project_id": project_id, "name": cluster_name})
        if len(data) != 1:
            errors = {"Error": f"{len(data)} clusters found by name: {cluster_name}"}
            raise JSONClickException(json.dumps(errors))
        cluster_id = data.pop()['id']

    return cluster_id

def get_project_id():
    """Return the default project ID from the profile configuration file, if available."""
    project_id = None

    if not os.getenv("OKS_PROFILE"):
        return
    
    CONFIG_FOLDER, _ = get_config_path()

    PROJECT_ID_FILE = f"{CONFIG_FOLDER}/{os.getenv('OKS_PROFILE')}.project_id"

    if os.path.exists(PROJECT_ID_FILE):
        with open(PROJECT_ID_FILE, 'r') as file:
            project_id = file.read()

    return project_id

def get_cluster_id():
    """Return the default cluster ID from the profile configuration file, if available."""
    cluster_id = None

    if not os.getenv("OKS_PROFILE"):
        return
    
    CONFIG_FOLDER, _ = get_config_path()

    CLUSTER_ID_FILE = f"{CONFIG_FOLDER}/{os.getenv('OKS_PROFILE')}.cluster_id"

    if os.path.exists(CLUSTER_ID_FILE):
        with open(CLUSTER_ID_FILE, 'r') as file:
            cluster_id = file.read()

    return cluster_id

def set_cluster_id(cluster_id):
    """Save the given cluster ID to the profile configuration file with secure permissions."""
    CONFIG_FOLDER, _ = get_config_path()

    if not os.path.exists(CONFIG_FOLDER):
        os.makedirs(CONFIG_FOLDER)

    if not os.getenv("OKS_PROFILE"):
        return

    CLUSTER_ID_FILE = f"{CONFIG_FOLDER}/{os.getenv('OKS_PROFILE')}.cluster_id"

    with open(CLUSTER_ID_FILE, 'w') as file:
        file.write(cluster_id)

    os.chmod(CLUSTER_ID_FILE, 0o600)

def set_project_id(project_id):
    """Save the given project ID to the profile configuration file with secure permissions."""
    CONFIG_FOLDER, _ = get_config_path()

    if not os.path.exists(CONFIG_FOLDER):
        os.makedirs(CONFIG_FOLDER)

    if not os.getenv("OKS_PROFILE"):
        return

    PROJECT_ID_FILE = f"{CONFIG_FOLDER}/{os.getenv('OKS_PROFILE')}.project_id"

    with open(PROJECT_ID_FILE, 'w') as file:
        file.write(project_id)

    os.chmod(PROJECT_ID_FILE, 0o600)

def login_profile(name):
    """
    Load and set environment variables for the given profile name.
    Raises an exception if the profile does not exist or lacks required info.
    """
    _, PROFILE_FILE = get_config_path()

    # check is profile name is defined by user as environment variable
    if name is None:
        if os.getenv('OKS_PROFILE') is None:
            name = "default"
        else:
            name = os.getenv('OKS_PROFILE')

    if os.path.exists(PROFILE_FILE):
        with open(PROFILE_FILE, 'r') as file:
            profiles = json.load(file)

        if name not in profiles:
            raise click.ClickException("Profile %s does not exist" % click.style(name, bold=True))

        os.environ["OKS_PROFILE"] = name
        os.environ["OKS_PROFILE_TYPE"] = profiles[name]['type']

        if profiles[name]['type'] == 'username/password':
            os.environ["OKS_USERNAME"] = profiles[name]['username']
            os.environ["OKS_PASSWORD"] = profiles[name]['password']
        else: # profiles[name]['type'] in ('ak/sk', 'signature')
            os.environ["OKS_ACCESS_KEY"] = profiles[name]['access_key']
            os.environ["OKS_SECRET_KEY"] = profiles[name]['secret_key']

        if not os.environ.get("OKS_ENDPOINT"):
            if 'endpoint' in profiles[name]:
                os.environ["OKS_ENDPOINT"] = profiles[name]['endpoint']
            elif 'region_name' in profiles[name]:
                os.environ["OKS_ENDPOINT"] = DEFAULT_API_URL.format(region=profiles[name]['region_name'])
            else:
                raise click.ClickException(f"Unable to find API endpoint for {click.style(name, bold=True)} profile")

        if 'region_name' in profiles[name]:
            os.environ["OKS_REGION"] = profiles[name]['region_name']

        return profiles[name]

    return {}

def format_row(data: dict, name: str, is_default: bool):
    """Parse status and dates from a cluster of project object and returns elements"""

    if not data.get('status'):
        raise click.ClickException("Can't find 'status' in project/cluster data")

    status = data.get('status')
    if status == 'ready':
        msg = click.style(status, fg='green')
    elif status in ['failed', 'deleted']:
        msg = click.style(status, fg='red')
    elif status in ['deploying', 'deleting', 'pending']:
        msg = click.style(status, fg='yellow')
    else:
        msg = status

    if is_default:
        default = "*"
    else:
        default = ""

    created_at = dateutil.parser.parse(data['created_at'])
    updated_at = dateutil.parser.parse(data['updated_at'])
    now = datetime.now(tz=created_at.tzinfo)

    row = [click.style(name, bold=True), human_readable.date_time(now - created_at), human_readable.date_time(now - updated_at), msg, default]
    return row, status, name

def profile_list():
    """Return all profiles as a dict, or empty if none."""
    _, PROFILE_FILE = get_config_path()

    if os.path.exists(PROFILE_FILE):
        with open(PROFILE_FILE, 'r') as file:
            profiles = json.load(file)
            return profiles
    
    return {}

def get_profiles():
    """Return list of profile names, or empty list."""
    _, PROFILE_FILE = get_config_path()

    if os.path.exists(PROFILE_FILE):
        with open(PROFILE_FILE, 'r') as f:
            data = json.load(f)
            if isinstance(data, dict):
                return list(data.keys())
    return []

def profile_completer(ctx, param, incomplete):
    """Autocomplete profile names starting with input."""
    profiles = get_profiles()
    return [CompletionItem(p) for p in profiles if p.startswith(incomplete)]

def cluster_completer(ctx, param, incomplete):
    profile = (
        ctx.params.get("profile")
        or getattr(ctx.parent, "params", {}).get("profile")
        or getattr(getattr(ctx.parent, "parent", None), "params", {}).get("profile")
        or "default"
    )

    try:
        if profile:
            login_profile(profile)
    except Exception:
        return []
    
    project_name = ctx.params.get("project_name") or getattr(ctx.parent, "params", {}).get("project_name")

    project_id = None
    try:
        projects = do_request("GET", "projects")
        if project_name:
            for p in projects:
                if p["name"] == project_name:
                    project_id = p["id"]
                    break
        else:
            project_id = get_project_id()
    except Exception:
        return []

    params = {}
    if project_id:
        params["project_id"] = project_id

    try:
        data = do_request("GET", "clusters", params=params)
    except Exception:
        return []

    cluster_names = [c["name"] for c in data]
    matches = [n for n in cluster_names if n.startswith(incomplete)] if incomplete else cluster_names
    return [CompletionItem(n) for n in matches]

def project_completer(ctx, param, incomplete):
    profile = (
        ctx.params.get("profile")
        or getattr(ctx.parent, "params", {}).get("profile")
        or getattr(getattr(ctx.parent, "parent", None), "params", {}).get("profile")
        or "default"
    )

    try:
        if profile:
            login_profile(profile)
    except Exception:
        return []

    try:
        data = do_request("GET", "projects")
    except Exception:
        return []

    project_names = [p["name"] for p in data]
    matches = [n for n in project_names if n.startswith(incomplete)] if incomplete else project_names
    return [CompletionItem(n) for n in matches]

def set_profile(name, obj: dict):
    """Add or update a profile in the profiles file."""
    _, PROFILE_FILE = get_config_path()

    if os.path.exists(PROFILE_FILE):
        with open(PROFILE_FILE, 'r+') as file:
            profiles = json.load(file)
            profiles[name] = obj

            profiles = json.dumps(profiles)

            file.seek(0)
            file.write(profiles)
            file.truncate()
    else:
        with open(PROFILE_FILE, 'w') as file:
            profiles = {
                name: obj
            }
            profiles = json.dumps(profiles)
            file.write(profiles)

    os.chmod(PROFILE_FILE, 0o600)

def remove_profile(name):
    """Remove a profile by name from the profiles file."""
    _, PROFILE_FILE = get_config_path()

    if os.path.exists(PROFILE_FILE):
        with open(PROFILE_FILE, 'r+') as file:
            profiles = json.load(file)
            del profiles[name]

            profiles = json.dumps(profiles)

            file.seek(0)
            file.write(profiles)
            file.truncate()

def get_cache(project, cluster, name, user, group):
    """Return path to cached item if it exists, else None."""
    CONFIG_FOLDER, _ = get_config_path()

    user = user or "default"
    group = group or "default"

    cluster_cache = pathlib.Path(CONFIG_FOLDER).joinpath("cache", f"{project}-{cluster}", user, group)
    item_path = cluster_cache.joinpath(name).absolute()

    try:
        with item_path.open():
            logging.info("cache found at %s", item_path)
            return item_path
    except Exception:
        logging.info("cache item %s %s %s not found", project, cluster, name)

def save_cache(project, cluster, name, data, user, group):
    """Save data to cache file and return its path."""
    CONFIG_FOLDER, _ = get_config_path()

    user = user or "default"
    group = group or "default"

    cluster_cache = pathlib.Path(CONFIG_FOLDER).joinpath("cache", f"{project}-{cluster}", user, group)
    item_path = cluster_cache.joinpath(name).absolute()

    if not cluster_cache.exists():
        cluster_cache.mkdir(parents = True)

    with item_path.open("w") as f:
        logging.info("saving cache at %s", item_path)
        f.write(data)

    os.chmod(item_path, 0o600)

    return item_path

def clear_cache():
    """Delete the entire cache directory."""
    CONFIG_FOLDER, _ = get_config_path()
    cache = pathlib.Path(CONFIG_FOLDER).joinpath("cache")
    shutil.rmtree(cache)

def get_all_cache(project, cluster, name):
    """Retrieve all cache entries for a project and cluster."""
    CONFIG_FOLDER, _ = get_config_path()
    cluster_cache_path = pathlib.Path(CONFIG_FOLDER).joinpath("cache", f"{project}-{cluster}")
    table = []

    if not os.path.exists(cluster_cache_path):
        logging.info(f"Cache directory '{cluster_cache_path}' does not exist.")
        return table

    for user in os.listdir(cluster_cache_path):
        user_path = os.path.join(cluster_cache_path, user)
        if os.path.isdir(user_path):
            for group in os.listdir(user_path):
                group_path = os.path.join(user_path, group)
                if os.path.isdir(group_path):
                    cache = get_cache(project, cluster, name, user, group)
                    table.append({"user": user,"group": group, "cache_path": cache})

    return table

def parse_jwt(token):
    """Decode and parse a JWT token payload as JSON."""
    try:
        payload_b64 = token.split('.')[1]
        padding = '=' * (4 - len(payload_b64) % 4)
        payload_json = base64.urlsafe_b64decode(payload_b64 + padding).decode('utf-8')
        return json.loads(payload_json)
    except (IndexError, ValueError):
        return None

def save_tokens(headers):
    """Save access and refresh tokens from response headers."""
    CONFIG_FOLDER, _ = get_config_path()
    if not headers.get('Access-Token') or not headers['Refresh-Token']:
        return

    if not os.getenv("OKS_PROFILE"):
        return

    ACCESS_TOKEN_FILE = f"{CONFIG_FOLDER}/{os.getenv('OKS_PROFILE')}.access_token"
    REFRESH_TOKEN_FILE = f"{CONFIG_FOLDER}/{os.getenv('OKS_PROFILE')}.refresh_token"

    with open(ACCESS_TOKEN_FILE, 'w') as file:
        file.write(headers['Access-Token'])

    with open(REFRESH_TOKEN_FILE, 'w') as file:
        file.write(headers['Refresh-Token'])

    os.chmod(ACCESS_TOKEN_FILE, 0o600)
    os.chmod(REFRESH_TOKEN_FILE, 0o600)

def is_tokens_valid():
    """Check if stored refresh token is still valid."""
    CONFIG_FOLDER, _ = get_config_path()
    if not os.getenv("OKS_PROFILE"):
        return

    REFRESH_TOKEN_FILE = f"{CONFIG_FOLDER}/{os.getenv('OKS_PROFILE')}.refresh_token"

    if not os.path.exists(REFRESH_TOKEN_FILE):
        return False

    with open(REFRESH_TOKEN_FILE, 'r') as file:
        refresh_token = file.read()

        decoded_refresh_token = parse_jwt(refresh_token)

        if decoded_refresh_token and decoded_refresh_token.get('exp'):

            current_time = int(time.time())

            if decoded_refresh_token['exp'] >= current_time + 5: # 5sec margin
                return True

    return False

def is_jwt_enabled():
    """Return True if JWT is enabled in the current profile."""
    _, PROFILE_FILE = get_config_path()

    if not os.getenv("OKS_PROFILE"):
        return

    name = os.getenv("OKS_PROFILE")

    if os.path.exists(PROFILE_FILE):
        with open(PROFILE_FILE, 'r') as file:
            profiles = json.load(file)

        if name not in profiles:
            raise click.ClickException("Profile %s does not exist" % click.style(name, bold=True))

        return profiles[name].get('jwt', False)

    return False

def get_token(token_type):
    """Retrieve stored token (access or refresh) for current profile."""
    CONFIG_FOLDER, _ = get_config_path()

    if not os.getenv("OKS_PROFILE"):
        return

    TOKEN_FILE = f"{CONFIG_FOLDER}/{os.getenv('OKS_PROFILE')}.{token_type}"

    if not os.path.exists(TOKEN_FILE):
        return ""

    with open(TOKEN_FILE, 'r') as file:
        token = file.read()
        return token

def remove_jwt_token(token_type):
    """Delete the specified JWT token file for current profile."""
    CONFIG_FOLDER, _ = get_config_path()

    if not os.getenv("OKS_PROFILE"):
        return

    TOKEN_FILE = f"{CONFIG_FOLDER}/{os.getenv('OKS_PROFILE')}.{token_type}"

    if os.path.exists(TOKEN_FILE):
        os.remove(TOKEN_FILE)

# OUTSCALE accepts a SigV4 signature for 15 minutes, stop using the token slightly earlier
SIGV4_TOKEN_LIFETIME = timedelta(minutes=14)

def get_sigv4_token_file():
    """Return the cache file of the SigV4 token for the current profile."""
    CONFIG_FOLDER, _ = get_config_path()

    if not os.getenv("OKS_PROFILE"):
        return None

    return f"{CONFIG_FOLDER}/{os.getenv('OKS_PROFILE')}.sigv4_token"

def decode_signed_requests_token(token):
    """Decode the JSON payload of an oks-sigv4 token."""
    try:
        return json.loads(base64.b64decode(token.partition('.')[2]))
    except ValueError:
        return None

def get_sigv4_token_expiration(token):
    """Return when the SigV4 token stops being usable, based on its AmzDate."""
    payload = decode_signed_requests_token(token)
    if not isinstance(payload, dict) or not isinstance(payload.get("AmzDate"), str):
        return None
    try:
        signed_at = datetime.strptime(payload["AmzDate"], '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return signed_at + SIGV4_TOKEN_LIFETIME

def get_sigv4_token(ak, region):
    """Return the cached SigV4 token if it was signed with `ak` for `region` and is still valid."""
    TOKEN_FILE = get_sigv4_token_file()

    if not TOKEN_FILE or not os.path.exists(TOKEN_FILE):
        return None

    with open(TOKEN_FILE, 'r') as file:
        token = file.read()

    payload = decode_signed_requests_token(token)
    if not isinstance(payload, dict) or payload.get("AccessKey") != ak or payload.get("Region") != region:
        return None

    expiration = get_sigv4_token_expiration(token)
    if not expiration or expiration < datetime.now(timezone.utc) + timedelta(seconds=5): # 5sec margin
        return None

    return token

def save_sigv4_token(token):
    """Save the SigV4 token for the current profile."""
    TOKEN_FILE = get_sigv4_token_file()

    if not TOKEN_FILE:
        return

    with os.fdopen(os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as file:
        file.write(token)

def remove_sigv4_token():
    """Delete the cached SigV4 token, return True if there was one."""
    TOKEN_FILE = get_sigv4_token_file()

    if TOKEN_FILE and os.path.exists(TOKEN_FILE):
        os.remove(TOKEN_FILE)
        return True
    return False

def save_request_sigv4_token(headers):
    """Cache the SigV4 token sent in request headers, once the API accepted it."""
    authorization = headers.get("Authorization", "")
    prefix = "Bearer oks-sigv4-"
    if authorization.startswith(prefix):
        save_sigv4_token(authorization[len("Bearer "):])

def detect_and_parse_input(input_data):
    """Parse input as JSON or YAML; raise error if invalid."""
    try:
        return json.loads(input_data)
    except json.JSONDecodeError:
        pass

    try:
        return yaml.safe_load(input_data)
    except yaml.YAMLError:
        pass

    raise click.BadParameter("Input file is neither valid JSON nor YAML.")

def verify_certificate(kubeconfig_str):
    """Check if the kubeconfig client certificate is still valid."""
    not_after_date = get_expiration_date(kubeconfig_str)

    if not_after_date:
        if not_after_date < datetime.now():
            return False
        else:
            return True
    return False

def get_expiration_date(kubeconfig_str):
    """Extract and return the client certificate expiration date."""
    kubeconfig = yaml.safe_load(kubeconfig_str)

    try:
        for user_entry in kubeconfig.get('users', []):
            user_details = user_entry['user']
            client_cert_data = user_details.get('client-certificate-data')

            if not client_cert_data:
                logging.info("No client certificate data found for user.")
                continue

            cert = decode_parse_certificate(client_cert_data)
            not_after = cert.get_notAfter().decode('ascii')
            not_after_date = datetime.strptime(not_after, '%Y%m%d%H%M%SZ')

            return not_after_date
    except AttributeError as e:
        logging.warning(f"Error occured reading kubeconfig: {e}")

def decode_parse_certificate(cert_str):
    """Parse base64 encoded certificate data and returns cert (X509) object"""
    try:
        ca_cert = base64.b64decode(cert_str)
        cert = OpenSSL.crypto.load_certificate(OpenSSL.crypto.FILETYPE_PEM, ca_cert)
        return cert
    except OpenSSL.crypto.Error as e:
        logging.info(f"ERROR: Can't parse base64 encoded certificate: {e}")

def kubeconfig_parse_fields(kubeconfig, cluster_name, user, group):
    """
    Load YAML kubeconfig and extract fields
    kubeconfig: Kubeconfig load file as string (YAML)
    cluster_name: Name of the cluster kubeconfig is related to
    user: user name of this kubeconfig (if set)
    group: user group name of this kubeconfig (if set)
    """
    kubeconfig_str = yaml.safe_load(kubeconfig)
    kubedata = []

    # Ensure loaded YAML returnes a valid dict object
    if not isinstance(kubeconfig_str, dict):
        return kubedata

    for context in kubeconfig_str.get('contexts', []):
        data = {}
        ctx_cluster = context.get('context').get('cluster', None)
        ctx_user = context.get('context').get('user', None)
        ctx_name = context.get('name')
        data.update({"context_name": ctx_name})

        for cluster in kubeconfig_str.get('clusters', []):
            if ctx_cluster == cluster.get('name', None):
                cls_server = cluster.get('cluster').get('server')
                if not cluster_name:
                    cluster_name = ctx_cluster
                data.update({"cluster_name": cluster_name, "server_name": cls_server})
                break

        for user_name in kubeconfig_str.get('users', []):
            if ctx_user == user_name.get('name'):
                cert_str = user_name.get('user').get('client-certificate-data')
                cert_obj = decode_parse_certificate(cert_str)
                expires_at = datetime.strptime(cert_obj.get_notAfter().decode('ascii'), '%Y%m%d%H%M%SZ')
                cn = cert_obj.get_subject().get_components()
                cn_user = f"CN={cn[0][1].decode('utf-8')}"
                cn_group = f"/O={cn[1][1].decode('utf-8')}" if len(cn) > 1 else ""
                data.update({"user": click.style(user, bold=True), "group": click.style(group, bold=True),
                             "expires_at": expires_at, "ctx_user": ctx_user, "cn": f"{cn_user}{cn_group}"})
                break
        kubedata.append(data)

    return kubedata

def retrieve_cp_sized(filepath, endpoint, key = None):
    """Fetch control plane sizes from API and save to file."""
    cp_list = do_request("GET", endpoint)
    if key:
        cp_list = cp_list.get(key)

    with open(filepath, "w") as file:
        json.dump(cp_list, file)

def shell_completions(ctx, param: click.core.Option, incomplete):
    """Provide shell autocompletions with cached API data."""
    CONFIG_FOLDER, _ = get_config_path()

    profiles = profile_list()
    profile = ctx.params["profile"] or ctx.parent.params["profile"] or ctx.parent.parent.params["profile"] or None

    # Check if OKS_PROFILE is set somehow
    if profile is None:
        if os.getenv('OKS_PROFILE') is None:
            profile = 'default'
        else:
            profile = os.getenv('OKS_PROFILE')

    if profile not in profiles:
        return []

    key = None

    login_profile(profile)

    if param.name == "version":
        endpoint = "clusters/limits/kubernetes_versions"
    elif param.name == "control_plane":
        endpoint = "clusters/limits/control_plane_plans"
    elif param.name == "zone":
        endpoint = "clusters/limits/cp_subregions"
    elif param.name == "disable_admission_plugins" and ctx.params["version"]:
        key = "DisableAdmissionPlugins"
        version = ctx.params["version"]
        endpoint = f"clusters/limits/admission_plugins?version={version}"
        param.name += f".{version}"
    elif param.name == "enable_admission_plugins" and ctx.params["version"]:
        key = "EnableAdmissionPlugins"
        version = ctx.params["version"]
        endpoint = f"clusters/limits/admission_plugins?version={version}"
        param.name += f".{version}"
    else:
        return []
    
    CP_SIZES_PATH = f"{CONFIG_FOLDER}/cache/{profile}.{param.name}"
    os.makedirs(f"{CONFIG_FOLDER}/cache", exist_ok=True)

    if os.path.exists(CP_SIZES_PATH):
        file_ctime = os.path.getctime(CP_SIZES_PATH)
        if datetime.timestamp(datetime.now()) - file_ctime > 300:
            retrieve_cp_sized(CP_SIZES_PATH, endpoint, key)
    else:
        retrieve_cp_sized(CP_SIZES_PATH, endpoint, key)

    if os.path.exists(CP_SIZES_PATH):
        with open(CP_SIZES_PATH, "r") as file:
            cp_list = json.load(file)
    else:
        cp_list = []

    # Handle comma-separated values
    if "," in incomplete:
        parts = incomplete.split(",")
        selected = set(parts[:-1])
        current = parts[-1]
        prefix = ",".join(parts[:-1])

        return [
            f"{prefix},{item}"
            for item in cp_list
            if item.startswith(current) and item not in selected
        ]

    return [k for k in cp_list if k.startswith(incomplete)]

def update_shell_profile(shell_profile, filepath):
    """Append source command to shell profile if not present."""
    if os.path.exists(shell_profile):
        with open(shell_profile, 'r') as f:
            lines = f.readlines()

        line_to_add = f". {filepath}\n"
        if line_to_add not in lines:
            with open(shell_profile, 'a') as f:
                f.write("\n" + line_to_add)

def find_shell_profile(home, shell_type):
    """Return user shell profile path or None if ambiguous."""
    shell_profile = None

    if shell_type == "bash":

        bash_profile = os.path.join(home, '.bash_profile')
        bashrc = os.path.join(home, '.bashrc')

        if os.path.exists(bash_profile) and os.path.exists(bashrc):
            return None

        if os.path.exists(bash_profile):
            shell_profile = bash_profile

        if os.path.exists(bashrc):
            shell_profile = bashrc

    elif shell_type == "zsh":

        zshrc = os.path.join(home, '.zshrc')
        profile = os.path.join(home, '.profile')

        if os.path.exists(zshrc) and os.path.exists(profile):
            return None

        if os.path.exists(zshrc):
            shell_profile = zshrc

        if os.path.exists(profile):
            shell_profile = profile

    return shell_profile

def install_completions(shell_type):
    """Install shell completion scripts for bash or zsh."""
    home = os.path.expanduser('~')

    if shell_type is None:
        try:
            shell_pid = os.getppid()
            result = subprocess.run(['ps', '-p', str(shell_pid), '-o', 'comm='], capture_output=True, text=True)
            shell_name = result.stdout.strip()

            shell_type = os.path.basename(shell_name).lstrip('-')
        except (subprocess.SubprocessError, FileNotFoundError):
            raise click.ClickException("Failed to determine shell type, please specify it by --type")

    completion_dir = os.path.join(home, ".oks_cli", "completions")
    os.makedirs(completion_dir, exist_ok=True)

    if shell_type == 'bash':
        subprocess.run(f'_OKS_CLI_COMPLETE=bash_source oks-cli > {completion_dir}/oks-cli.sh', shell=True)
        shell_profile = find_shell_profile(home, shell_type)
        if shell_profile:
            update_shell_profile(shell_profile, f"{completion_dir}/oks-cli.sh")
            click.echo(f"Autocompletion installed for {shell_type} in {completion_dir}.\nRestart your shell or source you {click.style(shell_profile, bold=True)} to enable it.")
        else:
            click.echo(
                "\nTo activate autocompletion on login please add following lines into your .bash_profile or .bashrc file:\n\n" +
                click.style('[ -s "$HOME/.oks_cli/completions/oks-cli.sh" ] && source "$HOME/.oks_cli/completions/oks-cli.sh"\n\n', bold=True) +
                "And to activate it now - please run:\n\n" +
                click.style('source "$HOME/.oks_cli/completions/oks-cli.sh"\n', bold=True)
            )

    elif shell_type == 'zsh':
        subprocess.run(f'_OKS_CLI_COMPLETE=zsh_source oks-cli > {completion_dir}/oks-cli.sh', shell=True)
        shell_profile = find_shell_profile(home, shell_type)
        if shell_profile:
            update_shell_profile(shell_profile, f"{completion_dir}/oks-cli.sh")
            click.echo(f"Autocompletion installed for {shell_type} in {completion_dir}.\nRestart your shell or source you {click.style(shell_profile, bold=True)} to enable it.")
        else:
            click.echo(
                "\nTo activate autocompletion on login please add following lines into your .profile or .zshrc file:\n\n" +
                click.style('[ -s "$HOME/.oks_cli/completions/oks-cli.sh" ] && source "$HOME/.oks_cli/completions/oks-cli.sh"\n\n', bold=True) +
                "And to activate it now - please run:\n\n" +
                click.style('source "$HOME/.oks_cli/completions/oks-cli.sh"\n', bold=True)
            )
    else:
        raise click.UsageError(f"Shell completions for {shell_type} are not implemented.")

def transform_tuple(data):
    """Convert tuple to list unless it contains only an empty string."""
    return [] if data == ('',) else list(data)

def cluster_create_in_background(cluster_config, text):
    """Forks and retries cluster creation in background until project ready or failed."""
    pid = os.fork()

    if pid == 0:  # Child process
        time.sleep(120) # Initial 2 mins pause
        for i in range(30): # retry every 30 seconds during 15 mins
            project = do_request("GET", f"projects/{cluster_config.get('project_id')}")

            if project.get("status") == "ready":
                do_request("POST", 'clusters', json=cluster_config)
                return
            elif project.get("status") == "failed":
                return

            time.sleep(30)
    else:  # Parent process
        click.echo(f"Task for create cluster started in background. PID: {pid}" + text)

def get_template(type):
    """Fetch and cache template, refresh if older than 15 minutes."""
    CONFIG_FOLDER, _ = get_config_path()

    TEMPLATE_PATH = f"{CONFIG_FOLDER}/cache/{type}.template"
    os.makedirs(f"{CONFIG_FOLDER}/cache", exist_ok=True)

    if os.path.exists(TEMPLATE_PATH):
        file_ctime = os.path.getctime(TEMPLATE_PATH)
        if datetime.timestamp(datetime.now()) - file_ctime > 900:
            template = do_request("GET", f"templates/{type}")
            with open(TEMPLATE_PATH, "w") as file:
                json.dump(template, file)
            os.chmod(TEMPLATE_PATH, 0o600)
        else:
            with open(TEMPLATE_PATH, "r") as file:
                template = json.load(file)
    else:
        template = do_request("GET", f"templates/{type}")
        with open(TEMPLATE_PATH, "w") as file:
            json.dump(template, file)
        os.chmod(TEMPLATE_PATH, 0o600)

    return template

def ctx_update(ctx, project_name=None, cluster_name=None, profile=None, overwrite=True):
    """Update context with project, cluster, and profile; optionally prevent overwrites."""
    if not hasattr(ctx, 'obj') or not ctx.obj:
        ctx.obj = {}

    if project_name is not None:
        if ctx.obj.get('project_name') and not overwrite:
            raise click.BadParameter("project-name already set before")
        ctx.obj['project_name'] = project_name

    if cluster_name is not None:
        if ctx.obj.get('cluster_name') and not overwrite:
            raise click.BadParameter("cluster-name already set before")
        ctx.obj['cluster_name'] = cluster_name
        
    if profile is not None:
        if ctx.obj.get('profile') and not overwrite:
            raise click.BadParameter("profile already set before")
        ctx.obj['profile'] = profile

    return (ctx.obj.get('project_name'), ctx.obj.get('cluster_name'), ctx.obj.get('profile'))

def get_project_name(project_name):
    """Return project name from ID or given name, else raise error."""
    if not project_name:
        project_id = get_project_id()
        if not project_id:
            raise click.BadParameter("--project-name must be specified, or a default project must be set")

        project = do_request("GET", f'projects/{project_id}')
        return project['name']
    else:
        return project_name

def get_cluster_name(cluster_name):
    """Return cluster name from ID or given name, else raise error."""
    if not cluster_name:
        cluster_id = get_cluster_id()
        if not cluster_id:
            raise click.BadParameter("--cluster_name must be specified, or a default cluster must be set")

        cluster = do_request("GET", f'clusters/{cluster_id}')
        return cluster['name']
    else:
        return cluster_name

def format_changed_row(table, row):
    """Format a single changed row maintaining table style."""
    new_table = prettytable.PrettyTable()
    new_table.field_names = table.field_names
    if table._style:
        new_table.set_style(table._style)
    new_table.header = False

    # Set the min width for each column
    for i, width in enumerate(table._widths):
        if i < len(new_table.field_names):
            new_table.min_width[new_table.field_names[i]] = width

    new_table.add_row(row)

    return new_table

def is_interesting_status(status):
    """Check if status is in the list of interesting statuses."""
    interesting_statuses = ["pending", "deploying", "updating", "upgrading", "deleting"]
    return status in interesting_statuses

def normalize_key_path(key_path: str) -> str:
    return re.sub(r'\[(\d+)\]', r'.\1', key_path)

def parse_value(value: str):
    value = value.strip()

    try:
        return json.loads(value)
    except Exception:
        pass

    if value.lower() == "true":
        return True
    if value.lower() == "false":
        return False


    if ',' in value:
        return [parse_value(v) for v in value.split(',')]

    return value

def apply_set_fields(target: dict, set_fields):
    for field in set_fields:
        if '=' not in field:
            raise click.ClickException(
                f"Malformed --set argument: '{field}' (expected key=value)"
            )

        raw_key, value_str = field.split('=', 1)
        key_path = normalize_key_path(raw_key)
        key_parts = key_path.split('.')
        value = parse_value(value_str)

        current = target
        for i, part in enumerate(key_parts[:-1]):
            next_part = key_parts[i + 1]

            is_index = part.isdigit()
            next_is_index = next_part.isdigit()

            if is_index:
                idx = int(part)
                if not isinstance(current, list):
                    current_parent = []
                    current[:] = current_parent  # if needed
                while len(current) <= idx:
                    current.append({})
                current = current[idx]
            else:
                if part not in current:
                    current[part] = [] if next_is_index else {}
                current = current[part]

        last = key_parts[-1]
        if last.isdigit():
            idx = int(last)
            if not isinstance(current, list):
                current[last] = []
            while len(current) <= idx:
                current.append(None)
            current[idx] = value
        else:
            current[last] = value