import re
import sys
import click
import questionary
from questionary import Choice, Style

from .utils import do_request, print_output, print_table, ctx_update, login_profile, find_project_id_by_name, \
                   find_cluster_id_by_name, profile_completer, project_completer, cluster_completer

MAX_DURATION_SECONDS = 30 * 24 * 3600
DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
DEFAULT_PERIOD = "7d"

CHECKBOX_STYLE = Style([
    ("acknowledged", "fg:ansigreen"),
    ("selected", "noreverse"),
])


def _parse_period(ctx, param, value):
    """Validate a period such as 30m, 12h or 7d (max 30 days)."""
    if value is None:
        return None

    match = re.fullmatch(r"\s*(\d+)\s*([smhdw])\s*", value)
    if not match:
        raise click.BadParameter(f"Invalid period '{value}'. Use a value such as 30m, 12h or 7d.")

    seconds = int(match.group(1)) * DURATION_UNITS[match.group(2)]
    if seconds <= 0 or seconds > MAX_DURATION_SECONDS:
        raise click.BadParameter("Period must be greater than 0 and at most 30 days.")

    return value.strip()


def _health_path(project_name, cluster_name):
    """Return the health API path of the cluster if a cluster name is given, of the project otherwise."""
    project_id = find_project_id_by_name(project_name)
    if cluster_name:
        cluster_id = find_cluster_id_by_name(project_id, cluster_name)
        return f"clusters/{cluster_id}/health"
    return f"projects/{project_id}/health"


def _get_issues(health_path):
    """Return all ongoing issues and the set of the acknowledged ones."""
    all_issues = do_request("GET", health_path, params={"acknowledged": "true"})["issues"]
    unacknowledged = set(do_request("GET", health_path)["issues"])
    acknowledged = {issue for issue in all_issues if issue not in unacknowledged}
    return all_issues, acknowledged


def _match_issues(requested, issues, error="is not reported"):
    """Resolve full issue lines, or prefixes ending with '*' (e.g. 'NPL-003: *'), to the issue lines reported by the API."""
    matched = []
    for value in requested:
        if value.endswith("*"):
            found = [issue for issue in issues if issue.startswith(value[:-1])]
        else:
            found = [issue for issue in issues if issue == value]
        if not found:
            raise click.BadParameter(f"Issue '{value}' {error}", param_hint="--issue")
        matched.extend(issue for issue in found if issue not in matched)
    return matched


def _select_issues(message, issues, acknowledged):
    """Interactive checkbox list, acknowledged issues are pre-checked and colored."""
    if not sys.stdin.isatty():
        raise click.UsageError("No terminal available for interactive selection, use --issue.")

    choices = []
    for issue in issues:
        if issue in acknowledged:
            choices.append(Choice([("class:acknowledged", f"{issue} (acknowledged)")], value=issue, checked=True))
        else:
            choices.append(Choice(issue, value=issue))

    selected = questionary.checkbox(
        message,
        choices=choices,
        style=CHECKBOX_STYLE,
        instruction="(space to select, enter to validate)",
    ).ask()

    if selected is None:
        raise click.Abort()
    return selected


def _remaining_acknowledged(health_path, data):
    """Acknowledgements still active after a DELETE, read back from the health endpoint.

    The DELETE response does not reliably list the remaining acknowledgements, so the
    expiration date is only kept when the response provides it.
    """
    until = {}
    if isinstance(data, list):
        until = {a["issue"]: a.get("acknowledged_until") for a in data if isinstance(a, dict) and "issue" in a}

    all_issues, acknowledged = _get_issues(health_path)
    return [{"issue": i, "acknowledged_until": until.get(i)} for i in all_issues if i in acknowledged]


def _print_acknowledged(data, output):
    if output in ("json", "yaml"):
        print_output(data, output)
    else:
        rows = [{**d, "acknowledged_until": d.get("acknowledged_until") or ""} for d in data]
        print_table(rows, [["Issue", "issue"], ["Acknowledged until", "acknowledged_until"]])


@click.group(help="Health issues related commands.")
@click.option('--project-name', '-p', required=False, help="Project Name", shell_complete=project_completer)
@click.option('--cluster-name', '--name', '-c', required=False, help="Cluster Name, target the cluster issues instead of the project ones", shell_complete=cluster_completer)
@click.option("--profile", help="Configuration profile to use", shell_complete=profile_completer)
@click.pass_context
def issue(ctx, project_name, cluster_name, profile):
    """Group of commands related to project and cluster health issues."""
    ctx_update(ctx, project_name, cluster_name, profile)


@issue.command('list', help="List unacknowledged health issues, or acknowledged ones with --acknowledged")
@click.option('--project-name', '-p', required=False, help="Project Name", shell_complete=project_completer)
@click.option('--cluster-name', '--name', '-c', required=False, help="Cluster Name", shell_complete=cluster_completer)
@click.option('--acknowledged', '-ack', 'acknowledged_only', is_flag=True, help="Show acknowledged issues instead of unacknowledged ones")
@click.option('--output', '-o', type=click.Choice(["json", "yaml"]), help="Specify output format, by default is a list")
@click.option("--profile", help="Configuration profile to use", shell_complete=profile_completer)
@click.pass_context
def issue_list(ctx, project_name, cluster_name, acknowledged_only, output, profile):
    """List issues with their acknowledgement status."""
    project_name, cluster_name, profile = ctx_update(ctx, project_name, cluster_name, profile)
    login_profile(profile)

    all_issues, acknowledged = _get_issues(_health_path(project_name, cluster_name))

    if acknowledged_only:
        _list_issues([i for i in all_issues if i in acknowledged], acknowledged, output, "No acknowledged issues.")
    else:
        _list_issues([i for i in all_issues if i not in acknowledged], acknowledged, output, "No unacknowledged issues.")


@issue.command('ack', help="Acknowledge health issues for a given period, or delete acknowledgements (--delete)")
@click.option('--project-name', '-p', required=False, help="Project Name", shell_complete=project_completer)
@click.option('--cluster-name', '--name', '-c', required=False, help="Cluster Name", shell_complete=cluster_completer)
@click.option('--period', 'period', callback=_parse_period,
              help=f"Acknowledgement period (e.g. 30m, 12h, 7d), at most 30d  [default: {DEFAULT_PERIOD}]")
@click.option('--issue', '-i', 'issues', multiple=True,
              help="Full issue line, or prefix ending with '*' (e.g. 'NPL-003: *'), skips the interactive selection")
@click.option('--delete', '-d', 'delete', is_flag=True, help="Delete acknowledgements instead of creating them")
@click.option('--output', '-o', type=click.Choice(["json", "yaml"]), help="Specify output format, by default is table")
@click.option("--profile", help="Configuration profile to use", shell_complete=profile_completer)
@click.pass_context
def issue_ack(ctx, project_name, cluster_name, period, issues, delete, output, profile):
    """Acknowledge issues; in interactive mode, unchecking an acknowledged issue deletes its acknowledgement."""
    if period and delete:
        raise click.UsageError("--period cannot be used with --delete.")

    project_name, cluster_name, profile = ctx_update(ctx, project_name, cluster_name, profile)
    login_profile(profile)

    health_path = _health_path(project_name, cluster_name)
    all_issues, acknowledged = _get_issues(health_path)

    if delete:
        _delete_acknowledgements(health_path, all_issues, acknowledged, issues, output)
    else:
        _acknowledge(health_path, all_issues, acknowledged, issues, period or DEFAULT_PERIOD, output)


def _list_issues(issues, acknowledged, output, empty_message="No ongoing issues."):
    if output:
        print_output([{"issue": i, "acknowledged": i in acknowledged} for i in issues], output)
        return

    if not issues:
        click.echo(empty_message)
        return

    for i in issues:
        if i in acknowledged:
            click.echo(click.style(f"{i} (acknowledged)", fg="green"))
        else:
            click.echo(i)


def _acknowledge(health_path, all_issues, acknowledged, issues, period, output):
    if issues:
        to_ack = _match_issues(issues, all_issues)
        to_unack = []
    else:
        if not all_issues:
            click.echo("No ongoing issues.")
            return
        selected = _select_issues(f"Select issues to acknowledge for {period}:", all_issues, acknowledged)
        to_ack = [i for i in selected if i not in acknowledged]
        to_unack = [i for i in all_issues if i in acknowledged and i not in selected]

    if not to_ack and not to_unack:
        click.echo("Nothing to change.")
        return

    data = None
    if to_unack:
        data = do_request("DELETE", f"{health_path}/acknowledged_issues", json={"issues": to_unack})
    if to_ack:
        body = {"issues": [{"issue": i, "duration": period} for i in to_ack]}
        data = do_request("POST", f"{health_path}/acknowledged_issues", json=body)
    else:
        data = _remaining_acknowledged(health_path, data)

    _print_acknowledged(data, output)


def _delete_acknowledgements(health_path, all_issues, acknowledged, issues, output):
    acknowledged_issues = [i for i in all_issues if i in acknowledged]

    if issues:
        to_unack = _match_issues(issues, acknowledged_issues, "is not acknowledged")
    else:
        if not acknowledged_issues:
            click.echo("No acknowledged issues.")
            return
        to_unack = _select_issues("Select acknowledgements to delete:", acknowledged_issues, set())

    if not to_unack:
        click.echo("Nothing to change.")
        return

    data = do_request("DELETE", f"{health_path}/acknowledged_issues", json={"issues": to_unack})
    _print_acknowledged(_remaining_acknowledged(health_path, data), output)
