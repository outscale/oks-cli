#!/usr/bin/env python3
import subprocess
import json
import sys
from typing import Optional, List, Literal

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("oks-cli", instructions="OKS (Outscale Kubernetes Service) management tools")

OKS_CLI = [sys.executable, "-m", "oks_cli.main"]
DEFAULT_TIMEOUT = 300

Region = Literal["eu-west-2", "cloudgouv-eu-west-1"]


def _run(args: List[str], input: Optional[str] = None, timeout: int = DEFAULT_TIMEOUT) -> str:
    # The MCP protocol runs over this process' stdin: never let oks-cli inherit it,
    # otherwise any interactive prompt would consume JSON-RPC messages.
    stdin_kwargs = {"input": input} if input is not None else {"stdin": subprocess.DEVNULL}
    try:
        result = subprocess.run(OKS_CLI + args, capture_output=True, text=True, timeout=timeout, **stdin_kwargs)
    except subprocess.TimeoutExpired:
        return json.dumps({"error": f"Command timed out after {timeout} seconds"})
    if result.returncode != 0:
        error = result.stderr.strip() or result.stdout.strip()
        return json.dumps({"error": error})
    return result.stdout.strip() or json.dumps({"success": True})


def _add(args: List[str], flag: str, value: Optional[str]) -> None:
    if value is not None:
        args += [flag, value]


def _add_bool(args: List[str], flag: str, value: Optional[bool]) -> None:
    if value is not None:
        args += [flag, str(value).lower()]


def _add_flag(args: List[str], flag: str, enabled: bool) -> None:
    if enabled:
        args.append(flag)


def _add_multi(args: List[str], flag: str, values: Optional[List[str]], clear_if_empty: bool = False) -> None:
    if values is None:
        return
    if not values and clear_if_empty:
        args += [flag, ""]
    for value in values:
        args += [flag, value]


# ─── PROJECT ────────────────────────────────────────────────────────────────

@mcp.tool()
def project_login(
    project_name: str,
    profile: Optional[str] = None,
) -> str:
    """
    Set the default OKS project used when project_name is omitted in other tools.

    Also resets the default cluster.
    """
    args = ["project", "login", "--project-name", project_name]
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def project_logout(
    profile: Optional[str] = None,
) -> str:
    """Unset the default OKS project (and the default cluster)."""
    args = ["project", "logout"]
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def project_list(
    project_name: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """List all OKS projects. Returns a JSON array of projects."""
    args = ["project", "list", "--output", "json"]
    _add(args, "--project-name", project_name)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def project_get(
    project_name: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """Get details of an OKS project by name (default project if omitted)."""
    args = ["project", "get", "--output", "json"]
    _add(args, "--project-name", project_name)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def project_create(
    project_name: Optional[str] = None,
    description: Optional[str] = None,
    cidr: Optional[str] = None,
    tags: Optional[str] = None,
    quirks: Optional[List[str]] = None,
    disable_api_termination: Optional[bool] = None,
    set_fields: Optional[List[str]] = None,
    filename: Optional[str] = None,
    dry_run: bool = False,
    profile: Optional[str] = None,
) -> str:
    """
    Create a new OKS project.

    project_name: required unless provided by `filename`.
    cidr: IP range for the project network (e.g. '10.0.0.0/16').
    tags: comma-separated key=value pairs, e.g. 'env=prod,team=ops'.
    disable_api_termination: when True, prevents deletion via API.
    set_fields: arbitrary nested fields as 'key.path=value', e.g. 'auth.oidc.issuer-url=https://...'.
    filename: path to a JSON or YAML project definition on the machine running this server.
              Other arguments override the values from the file.
    dry_run: only return the object that would be sent, without creating anything.
    """
    args = ["project", "create", "--output", "json"]
    _add(args, "--project-name", project_name)
    _add(args, "--description", description)
    _add(args, "--cidr", cidr)
    _add(args, "--tags", tags)
    _add_multi(args, "--quirk", quirks)
    _add_bool(args, "--disable-api-termination", disable_api_termination)
    _add_multi(args, "--set", set_fields)
    _add(args, "--filename", filename)
    _add_flag(args, "--dry-run", dry_run)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def project_update(
    project_name: Optional[str] = None,
    description: Optional[str] = None,
    tags: Optional[str] = None,
    quirks: Optional[List[str]] = None,
    disable_api_termination: Optional[bool] = None,
    set_fields: Optional[List[str]] = None,
    dry_run: bool = False,
    profile: Optional[str] = None,
) -> str:
    """
    Update an existing OKS project (default project if project_name is omitted).

    tags: comma-separated key=value pairs. Pass an empty string to clear all tags.
    quirks: list of quirks. Pass an empty list to clear all quirks.
    disable_api_termination: when True, prevents deletion via API.
    set_fields: arbitrary nested fields as 'key.path=value'.
    dry_run: only return the patch that would be sent, without applying it.
    """
    args = ["project", "update", "--output", "json"]
    _add(args, "--project-name", project_name)
    _add(args, "--description", description)
    _add(args, "--tags", tags)
    _add_multi(args, "--quirk", quirks, clear_if_empty=True)
    _add_bool(args, "--disable-api-termination", disable_api_termination)
    _add_multi(args, "--set", set_fields)
    _add_flag(args, "--dry-run", dry_run)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def project_delete(
    project_name: Optional[str] = None,
    dry_run: bool = False,
    profile: Optional[str] = None,
) -> str:
    """
    Delete an OKS project by name. This action is irreversible.

    All clusters inside the project must be deleted first.
    Use dry_run=True to check what would be deleted without deleting it.
    """
    args = ["project", "delete", "--force", "--output", "json"]
    _add(args, "--project-name", project_name)
    _add_flag(args, "--dry-run", dry_run)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def project_quotas(
    project_name: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """Get resource quotas (max/used values) for an OKS project."""
    args = ["project", "quotas", "--output", "json"]
    _add(args, "--project-name", project_name)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def project_snapshots(
    project_name: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """List volume snapshots associated with an OKS project."""
    args = ["project", "snapshots", "--output", "json"]
    _add(args, "--project-name", project_name)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def project_publicips(
    project_name: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """List public IP addresses allocated to an OKS project."""
    args = ["project", "publicips", "--output", "json"]
    _add(args, "--project-name", project_name)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def project_nets(
    project_name: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """List nets (VPCs) associated with an OKS project."""
    args = ["project", "nets", "--output", "json"]
    _add(args, "--project-name", project_name)
    _add(args, "--profile", profile)
    return _run(args)


# ─── CLUSTER ────────────────────────────────────────────────────────────────

@mcp.tool()
def cluster_login(
    cluster_name: str,
    profile: Optional[str] = None,
) -> str:
    """
    Set the default OKS cluster used when cluster_name is omitted in other tools.

    The cluster is looked up in the default project (see project_login).
    """
    args = ["cluster", "login", "--cluster-name", cluster_name]
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def cluster_logout(
    profile: Optional[str] = None,
) -> str:
    """Unset the default OKS cluster."""
    args = ["cluster", "logout"]
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def cluster_list(
    project_name: Optional[str] = None,
    cluster_name: Optional[str] = None,
    all_projects: bool = False,
    profile: Optional[str] = None,
) -> str:
    """
    List OKS clusters.

    Set all_projects=True to list clusters across all projects.
    Filter by project_name or cluster_name for narrower results.
    """
    args = ["cluster", "list", "--output", "json"]
    _add(args, "--project-name", project_name)
    _add(args, "--cluster-name", cluster_name)
    _add_flag(args, "--all", all_projects)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def cluster_get(
    cluster_name: Optional[str] = None,
    project_name: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """Get detailed information about an OKS cluster (default cluster if omitted)."""
    args = ["cluster", "get", "--output", "json"]
    _add(args, "--cluster-name", cluster_name)
    _add(args, "--project-name", project_name)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def cluster_create(
    cluster_name: Optional[str] = None,
    project_name: Optional[str] = None,
    description: Optional[str] = None,
    version: Optional[str] = None,
    admin_whitelist: Optional[str] = None,
    control_plane: Optional[str] = None,
    zones: Optional[List[str]] = None,
    cp_multi_az: bool = False,
    cidr_pods: Optional[str] = None,
    cidr_service: Optional[str] = None,
    enable_admission_plugins: Optional[str] = None,
    disable_admission_plugins: Optional[str] = None,
    tags: Optional[str] = None,
    quirks: Optional[List[str]] = None,
    disable_api_termination: Optional[bool] = None,
    set_fields: Optional[List[str]] = None,
    filename: Optional[str] = None,
    dry_run: bool = False,
    profile: Optional[str] = None,
) -> str:
    """
    Create a new OKS Kubernetes cluster.

    cluster_name: required unless provided by `filename`.
    version: Kubernetes version, as listed by the OKS API for the profile's region.
    admin_whitelist: comma-separated CIDRs allowed to reach the API server.
                     Use 'my-ip' to automatically include your current public IP.
    control_plane: control plane plan name, as listed by the OKS API for the profile's region.
    zones: control plane availability zones (e.g. ['eu-west-2a']). More than one zone enables multi-AZ.
    cp_multi_az: enable a multi-AZ control plane.
    cidr_pods: CIDR block for pod networking.
    cidr_service: CIDR block for service networking.
    enable_admission_plugins / disable_admission_plugins: comma-separated admission plugin names.
    tags: comma-separated key=value pairs, e.g. 'env=prod,team=ops'.
    disable_api_termination: when True, prevents deletion via API.
    set_fields: arbitrary nested fields as 'key.path=value', e.g. 'auth.oidc.issuer-url=https://...'.
    filename: path to a JSON or YAML cluster definition on the machine running this server.
              Other arguments override the values from the file.
    dry_run: only return the object that would be sent, without creating anything.
    """
    args = ["cluster", "create", "--output", "json"]
    _add(args, "--cluster-name", cluster_name)
    _add(args, "--project-name", project_name)
    _add(args, "--description", description)
    _add(args, "--version", version)
    _add(args, "--admin", admin_whitelist)
    _add(args, "--control-plane", control_plane)
    _add_multi(args, "--zone", zones)
    _add_flag(args, "--cp-multi-az", cp_multi_az)
    _add(args, "--cidr-pods", cidr_pods)
    _add(args, "--cidr-service", cidr_service)
    _add(args, "--enable-admission-plugins", enable_admission_plugins)
    _add(args, "--disable-admission-plugins", disable_admission_plugins)
    _add(args, "--tags", tags)
    _add_multi(args, "--quirk", quirks)
    _add_bool(args, "--disable-api-termination", disable_api_termination)
    _add_multi(args, "--set", set_fields)
    _add(args, "--filename", filename)
    _add_flag(args, "--dry-run", dry_run)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def cluster_update(
    cluster_name: Optional[str] = None,
    project_name: Optional[str] = None,
    description: Optional[str] = None,
    version: Optional[str] = None,
    admin_whitelist: Optional[str] = None,
    control_plane: Optional[str] = None,
    enable_admission_plugins: Optional[str] = None,
    disable_admission_plugins: Optional[str] = None,
    tags: Optional[str] = None,
    quirks: Optional[List[str]] = None,
    disable_api_termination: Optional[bool] = None,
    set_fields: Optional[List[str]] = None,
    filename: Optional[str] = None,
    dry_run: bool = False,
    profile: Optional[str] = None,
) -> str:
    """
    Update an existing OKS cluster configuration (default cluster if cluster_name is omitted).

    admin_whitelist: comma-separated CIDRs. Use 'my-ip' for your current IP.
                     Pass an empty string to clear the whitelist.
    enable_admission_plugins / disable_admission_plugins: comma-separated plugin names.
                     Pass an empty string to clear the list.
    tags: comma-separated key=value pairs. Pass an empty string to clear.
    quirks: list of quirks. Pass an empty list to clear all quirks.
    set_fields: arbitrary nested fields as 'key.path=value'.
    filename: path to a JSON or YAML patch on the machine running this server.
    dry_run: only return the patch that would be sent, without applying it.
    """
    args = ["cluster", "update", "--output", "json"]
    _add(args, "--cluster-name", cluster_name)
    _add(args, "--project-name", project_name)
    _add(args, "--description", description)
    _add(args, "--version", version)
    _add(args, "--admin", admin_whitelist)
    _add(args, "--control-plane", control_plane)
    _add(args, "--enable-admission-plugins", enable_admission_plugins)
    _add(args, "--disable-admission-plugins", disable_admission_plugins)
    _add(args, "--tags", tags)
    _add_multi(args, "--quirk", quirks, clear_if_empty=True)
    _add_bool(args, "--disable-api-termination", disable_api_termination)
    _add_multi(args, "--set", set_fields)
    _add(args, "--filename", filename)
    _add_flag(args, "--dry-run", dry_run)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def cluster_upgrade(
    cluster_name: Optional[str] = None,
    project_name: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """
    Upgrade an OKS cluster to the latest supported Kubernetes version.

    This triggers a rolling upgrade of the control plane and nodes.
    The operation is irreversible — you cannot downgrade after upgrading.
    """
    args = ["cluster", "upgrade", "--force", "--output", "json"]
    _add(args, "--cluster-name", cluster_name)
    _add(args, "--project-name", project_name)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def cluster_delete(
    cluster_name: Optional[str] = None,
    project_name: Optional[str] = None,
    dry_run: bool = False,
    profile: Optional[str] = None,
) -> str:
    """
    Delete an OKS cluster by name. This action is irreversible.

    All nodepools and workloads inside the cluster will be destroyed.
    Use dry_run=True to check what would be deleted without deleting it.
    """
    args = ["cluster", "delete", "--force", "--output", "json"]
    _add(args, "--cluster-name", cluster_name)
    _add(args, "--project-name", project_name)
    _add_flag(args, "--dry-run", dry_run)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def cluster_kubeconfig(
    cluster_name: Optional[str] = None,
    project_name: Optional[str] = None,
    user: Optional[str] = None,
    group: Optional[str] = None,
    ttl: Optional[str] = None,
    output: Literal["yaml", "json", "table"] = "yaml",
    wide: bool = False,
    print_path: bool = False,
    refresh: bool = False,
    nacl: bool = False,
    profile: Optional[str] = None,
) -> str:
    """
    Fetch the kubeconfig for an OKS cluster. Returns YAML content by default.

    ttl: certificate validity duration in human-readable format (e.g. '5h', '1d', '1w').
    user: request a kubeconfig scoped to a specific EIM user.
    group: request a kubeconfig scoped to a specific group.
    output: 'table' returns a summary (user, group, expiration date) instead of the kubeconfig.
    wide: add certificate and context details to the 'table' output.
    print_path: return the local path of the cached kubeconfig instead of its content.
    refresh: ignore the cached kubeconfig and fetch a new one from the API.
    nacl: use public key encryption on the wire (requires API support).
    """
    args = ["cluster", "kubeconfig", "--output", output]
    _add(args, "--cluster-name", cluster_name)
    _add(args, "--project-name", project_name)
    _add(args, "--user", user)
    _add(args, "--group", group)
    _add(args, "--ttl", ttl)
    _add_flag(args, "--wide", wide)
    _add_flag(args, "--print-path", print_path)
    _add_flag(args, "--refresh", refresh)
    _add_flag(args, "--nacl", nacl)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def cluster_kubectl(
    kubectl_args: List[str],
    cluster_name: Optional[str] = None,
    project_name: Optional[str] = None,
    user: Optional[str] = None,
    group: Optional[str] = None,
    stdin: Optional[str] = None,
    timeout: int = DEFAULT_TIMEOUT,
    profile: Optional[str] = None,
) -> str:
    """
    Run kubectl against an OKS cluster, using its kubeconfig (fetched and cached automatically).

    kubectl_args: arguments passed verbatim to kubectl, e.g. ['get', 'pods', '-A', '-o', 'json'].
    stdin: content piped to kubectl, e.g. a manifest with kubectl_args=['apply', '-f', '-'].
    timeout: seconds before the command is killed. Interactive or streaming commands
             (exec -it, edit, logs -f, get -w) are not supported.
    user / group: use a kubeconfig scoped to this EIM user / group.
    """
    args = ["cluster", "kubectl"]
    _add(args, "--cluster-name", cluster_name)
    _add(args, "--project-name", project_name)
    _add(args, "--user", user)
    _add(args, "--group", group)
    _add(args, "--profile", profile)
    args += ["--"] + list(kubectl_args)
    return _run(args, input=stdin, timeout=timeout)


# ─── NODEPOOL ───────────────────────────────────────────────────────────────

def _nodepool_args(cluster_name, project_name, user, group, profile) -> List[str]:
    args = ["cluster", "nodepool"]
    _add(args, "--cluster-name", cluster_name)
    _add(args, "--project-name", project_name)
    _add(args, "--user", user)
    _add(args, "--group", group)
    _add(args, "--profile", profile)
    return args


@mcp.tool()
def nodepool_list(
    cluster_name: Optional[str] = None,
    project_name: Optional[str] = None,
    user: Optional[str] = None,
    group: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """List nodepools in an OKS cluster (uses kubectl under the hood, returns a text table)."""
    args = _nodepool_args(cluster_name, project_name, user, group, profile)
    args += ["list"]
    return _run(args)


@mcp.tool()
def nodepool_create(
    nodepool_name: str = "nodepool01",
    zones: Optional[List[str]] = None,
    cluster_name: Optional[str] = None,
    project_name: Optional[str] = None,
    count: int = 2,
    vmtype: str = "tinav6.c2r4p3",
    filename: Optional[str] = None,
    dry_run: bool = False,
    user: Optional[str] = None,
    group: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """
    Create a new nodepool in an OKS cluster.

    zones: list of availability zone names (e.g. ['eu-west-2a']). Required unless provided by `filename`.
    vmtype: VM instance type (default: tinav6.c2r4p3).
    count: desired number of nodes (default: 2).
    filename: path to a JSON or YAML nodepool manifest on the machine running this server.
              When set, nodepool_name, count, vmtype and zones are ignored.
    dry_run: only return the manifest that would be applied, without creating anything.
    """
    args = _nodepool_args(cluster_name, project_name, user, group, profile)
    args += [
        "create",
        "--nodepool-name", nodepool_name,
        "--count", str(count),
        "--type", vmtype,
        "--output", "json",
    ]
    _add_multi(args, "--zone", zones)
    _add(args, "--filename", filename)
    _add_flag(args, "--dry-run", dry_run)
    return _run(args)


@mcp.tool()
def nodepool_delete(
    nodepool_name: str,
    cluster_name: Optional[str] = None,
    project_name: Optional[str] = None,
    user: Optional[str] = None,
    group: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """Delete a nodepool from an OKS cluster. This action is irreversible."""
    args = _nodepool_args(cluster_name, project_name, user, group, profile)
    args += ["delete", "--nodepool-name", nodepool_name, "--force"]
    return _run(args)


# ─── NETPEERING ─────────────────────────────────────────────────────────────

def _netpeering_args(user, group) -> List[str]:
    args = ["netpeering"]
    _add(args, "--user", user)
    _add(args, "--group", group)
    return args


@mcp.tool()
def netpeering_list(
    cluster_name: Optional[str] = None,
    project_name: Optional[str] = None,
    user: Optional[str] = None,
    group: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """List NetPeerings attached to an OKS cluster (uses kubectl under the hood)."""
    args = _netpeering_args(user, group)
    args += ["list", "--output", "json"]
    _add(args, "--cluster-name", cluster_name)
    _add(args, "--project-name", project_name)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def netpeering_get(
    netpeering_id: str,
    cluster_name: Optional[str] = None,
    project_name: Optional[str] = None,
    user: Optional[str] = None,
    group: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """Get details of a specific NetPeering by its ID."""
    args = _netpeering_args(user, group)
    args += ["get", "--netpeering-id", netpeering_id, "--output", "json"]
    _add(args, "--cluster-name", cluster_name)
    _add(args, "--project-name", project_name)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def netpeering_create(
    target_project: str,
    target_cluster: str,
    source_project: Optional[str] = None,
    source_cluster: Optional[str] = None,
    netpeering_name: Optional[str] = None,
    user: Optional[str] = None,
    group: Optional[str] = None,
    dry_run: bool = False,
    profile: Optional[str] = None,
) -> str:
    """
    Create a NetPeering between two OKS clusters.

    A NetPeering connects the networks of two clusters so their pods can communicate.
    Both source and target clusters must be in a Ready state, and the project CIDRs must not overlap.
    source_project / source_cluster default to the default project / cluster.
    user / group: use a kubeconfig scoped to this EIM user / group.
    dry_run: only return the objects that would be created.
    """
    args = ["netpeering", "create", "--force", "--output", "json"]
    _add(args, "--project-name", source_project)
    _add(args, "--cluster-name", source_cluster)
    args += ["--target-project", target_project, "--target-cluster", target_cluster]
    _add(args, "--netpeering-name", netpeering_name)
    _add(args, "--user", user)
    _add(args, "--group", group)
    _add_flag(args, "--dry-run", dry_run)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def netpeering_delete(
    netpeering_id: str,
    cluster_name: Optional[str] = None,
    project_name: Optional[str] = None,
    user: Optional[str] = None,
    group: Optional[str] = None,
    dry_run: bool = False,
    profile: Optional[str] = None,
) -> str:
    """
    Delete a NetPeering by ID. This action is irreversible.

    Use dry_run=True to check what would be deleted without deleting it.
    """
    args = _netpeering_args(user, group)
    args += ["delete", "--netpeering-id", netpeering_id, "--force"]
    _add(args, "--cluster-name", cluster_name)
    _add(args, "--project-name", project_name)
    _add_flag(args, "--dry-run", dry_run)
    _add(args, "--profile", profile)
    return _run(args)


# ─── USER ───────────────────────────────────────────────────────────────────

@mcp.tool()
def user_list(
    project_name: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """List EIM users provisioned for an OKS project."""
    args = ["user", "list", "--output", "json"]
    _add(args, "--project-name", project_name)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def user_types(
    project_name: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """List the EIM user types available for an OKS project (valid values for user_create)."""
    args = ["user", "types", "--output", "json"]
    _add(args, "--project-name", project_name)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def user_create(
    user_type: str,
    project_name: Optional[str] = None,
    ttl: Optional[str] = None,
    nacl: bool = False,
    profile: Optional[str] = None,
) -> str:
    """
    Create a new EIM user for an OKS project. The result contains the user's credentials.

    user_type: one of the types returned by user_types.
    ttl: credential validity duration (e.g. '5h', '1d', '1w'). Default is 1w.
    nacl: use public key encryption on the wire.
    """
    args = ["user", "create", "--user", user_type, "--output", "json"]
    _add(args, "--project-name", project_name)
    _add(args, "--ttl", ttl)
    _add_flag(args, "--nacl", nacl)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def user_delete(
    username: str,
    project_name: Optional[str] = None,
    dry_run: bool = False,
    profile: Optional[str] = None,
) -> str:
    """
    Delete an EIM user from an OKS project. This action is irreversible.

    Use dry_run=True to check what would be deleted without deleting it.
    """
    args = ["user", "delete", "--user", username, "--force", "--output", "json"]
    _add(args, "--project-name", project_name)
    _add_flag(args, "--dry-run", dry_run)
    _add(args, "--profile", profile)
    return _run(args)


# ─── QUOTAS ─────────────────────────────────────────────────────────────────

@mcp.tool()
def quotas_get(
    profile: Optional[str] = None,
) -> str:
    """Get global OKS resource quotas for the current account."""
    args = ["quotas", "--output", "json"]
    _add(args, "--profile", profile)
    return _run(args)


# ─── PROFILE ────────────────────────────────────────────────────────────────

@mcp.tool()
def profile_list() -> str:
    """List configured oks-cli profiles (credentials are never returned)."""
    return _run(["profile", "list", "--output", "json"])


@mcp.tool()
def profile_add(
    region: Region,
    profile_name: Optional[str] = None,
    access_key: Optional[str] = None,
    secret_key: Optional[str] = None,
    username: Optional[str] = None,
    password: Optional[str] = None,
    endpoint: Optional[str] = None,
    jwt: Optional[bool] = None,
    replace: bool = False,
) -> str:
    """
    Add an oks-cli profile, authenticated by access_key + secret_key or by username + password.

    Credentials passed here go through the model context: prefer running
    `oks-cli profile add` yourself when possible.
    profile_name: defaults to 'default'.
    endpoint: custom API endpoint, defaults to the region's endpoint.
    jwt: enable JWT authentication.
    replace: overwrite the profile if it already exists (otherwise the command fails).
    """
    args = ["profile", "add", "--region", region]
    _add(args, "--profile-name", profile_name)
    _add(args, "--access-key", access_key)
    _add(args, "--secret-key", secret_key)
    _add(args, "--username", username)
    _add(args, "--password", password)
    _add(args, "--endpoint", endpoint)
    _add_bool(args, "--jwt", jwt)
    return _run(args, input="y\n" if replace else None)


@mcp.tool()
def profile_update(
    profile_name: str,
    new_name: Optional[str] = None,
    region: Optional[Region] = None,
    endpoint: Optional[str] = None,
    jwt: Optional[bool] = None,
) -> str:
    """
    Update an existing oks-cli profile.

    new_name: rename the profile.
    jwt: enable or disable JWT authentication.
    """
    args = ["profile", "update", "--profile-name", profile_name, "--force"]
    _add(args, "--new-name", new_name)
    _add(args, "--region", region)
    _add(args, "--endpoint", endpoint)
    _add_bool(args, "--jwt", jwt)
    return _run(args)


@mcp.tool()
def profile_delete(
    profile_name: str,
) -> str:
    """Delete an oks-cli profile and its stored credentials. This action is irreversible."""
    return _run(["profile", "delete", "--profile-name", profile_name, "--force"])


# ─── CACHE ──────────────────────────────────────────────────────────────────

@mcp.tool()
def cache_kubeconfigs(
    cluster_name: Optional[str] = None,
    project_name: Optional[str] = None,
    profile: Optional[str] = None,
) -> str:
    """List cached kubeconfigs of an OKS cluster with their user, group and expiration date (text table)."""
    args = ["cache", "kubeconfigs"]
    _add(args, "--cluster-name", cluster_name)
    _add(args, "--project-name", project_name)
    _add(args, "--profile", profile)
    return _run(args)


@mcp.tool()
def cache_clear() -> str:
    """Clear the whole oks-cli cache (cached kubeconfigs and templates)."""
    return _run(["cache", "clear", "--force"])


# ─── MISC ───────────────────────────────────────────────────────────────────

@mcp.tool()
def version() -> str:
    """Return the installed oks-cli version."""
    return _run(["version"])


@mcp.tool()
def fullhelp() -> str:
    """Return the detailed help of every oks-cli command."""
    return _run(["fullhelp"])


@mcp.tool()
def install_completion(
    shell: Literal["bash", "zsh"],
) -> str:
    """Install oks-cli shell completion for the current user (writes to ~/.oks_cli and the shell profile)."""
    return _run(["install-completion", "--type", shell])


def main():
    mcp.run()


if __name__ == "__main__":
    main()
