import asyncio
import json
import subprocess
from unittest.mock import patch, MagicMock

import click
import pytest

pytest.importorskip("mcp")

from oks_cli import mcp_server
from oks_cli.main import cli

REQUIRED_ARGS = {
    "project_login": {"project_name": "p"},
    "cluster_login": {"cluster_name": "c"},
    "cluster_kubectl": {"kubectl_args": ["get", "pods"]},
    "nodepool_delete": {"nodepool_name": "np"},
    "netpeering_get": {"netpeering_id": "pcx-1"},
    "netpeering_create": {"target_project": "tp", "target_cluster": "tc"},
    "netpeering_delete": {"netpeering_id": "pcx-1"},
    "user_create": {"user_type": "t"},
    "user_delete": {"username": "u"},
    "profile_add": {"region": "eu-west-2"},
    "profile_update": {"profile_name": "default"},
    "profile_delete": {"profile_name": "default"},
    "install_completion": {"shell": "zsh"},
}

# Options that only change how a table is rendered, or stream forever: they have no MCP equivalent.
NOT_EXPOSED_PARAMS = {"plain", "msword", "watch", "deleted", "uuid", "verbose", "help"}


def _tool_names():
    return [tool.name for tool in asyncio.run(mcp_server.mcp.list_tools())]


def _call(tool_name, **kwargs):
    """Call an MCP tool with subprocess.run mocked, return the oks-cli args and the run kwargs."""
    with patch("oks_cli.mcp_server.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="{}", stderr="")
        getattr(mcp_server, tool_name)(**kwargs)
    cmd = mock_run.call_args.args[0]
    assert cmd[:len(mcp_server.OKS_CLI)] == mcp_server.OKS_CLI
    return cmd[len(mcp_server.OKS_CLI):], mock_run.call_args.kwargs


def _parse(args):
    """Parse args with the real Click CLI, return [(command_name, params), ...] for each level."""
    ctx = cli.make_context("oks-cli", list(args))
    levels = []
    while isinstance(ctx.command, click.Group):
        rest = [*ctx._protected_args, *ctx.args]
        name, command, sub_args = ctx.command.resolve_command(ctx, rest)
        ctx = command.make_context(name, sub_args, parent=ctx)
        levels.append((name, ctx.params))
    return levels


def _leaf_params(args):
    return _parse(args)[-1][1]


def _leaf_commands(group, path=()):
    for name, command in group.commands.items():
        if isinstance(command, click.Group):
            yield from _leaf_commands(command, path + (name,))
        else:
            yield path + (name,)


@pytest.mark.parametrize("tool_name", _tool_names())
def test_every_tool_builds_valid_cli_args(tool_name):
    args, _ = _call(tool_name, **REQUIRED_ARGS.get(tool_name, {}))
    _parse(args)


def test_every_cli_command_has_a_tool():
    covered = set()
    for tool_name in _tool_names():
        args, _ = _call(tool_name, **REQUIRED_ARGS.get(tool_name, {}))
        covered.add(tuple(name for name, _ in _parse(args)))

    missing = set(_leaf_commands(cli)) - covered
    assert not missing, f"CLI commands without MCP tool: {sorted(missing)}"


def test_run_never_inherits_stdin():
    _, kwargs = _call("project_list")
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert kwargs["timeout"] == mcp_server.DEFAULT_TIMEOUT
    assert "input" not in kwargs


def test_run_returns_error_on_failure():
    with patch("oks_cli.mcp_server.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="boom")
        assert json.loads(mcp_server.project_list()) == {"error": "boom"}


def test_run_returns_error_on_timeout():
    with patch("oks_cli.mcp_server.subprocess.run", side_effect=subprocess.TimeoutExpired("oks-cli", 5)):
        result = json.loads(mcp_server.cluster_kubectl(kubectl_args=["get", "pods"], timeout=5))
    assert result == {"error": "Command timed out after 5 seconds"}


def test_cluster_create_all_options(tmp_path):
    cluster_file = tmp_path / "cluster.yaml"
    cluster_file.write_text("name: from-file\n")

    args, _ = _call(
        "cluster_create",
        cluster_name="c1", project_name="p1", description="d", version="1.32",
        admin_whitelist="my-ip", control_plane="cp", zones=["eu-west-2a", "eu-west-2b"],
        cp_multi_az=True, cidr_pods="10.0.0.0/16", cidr_service="10.1.0.0/16",
        enable_admission_plugins="A,B", disable_admission_plugins="C", tags="k=v",
        quirks=["q1", "q2"], disable_api_termination=True, set_fields=["a.b=1"],
        filename=str(cluster_file), dry_run=True, profile="prof",
    )
    params = _leaf_params(args)

    assert params["cluster_name"] == "c1"
    assert params["zone"] == ("eu-west-2a", "eu-west-2b")
    assert params["cp_multi_az"] is True
    assert params["enable_admission_plugins"] == "A,B"
    assert params["disable_admission_plugins"] == "C"
    assert params["quirk"] == ("q1", "q2")
    assert params["disable_api_termination"] is True
    assert params["set_fields"] == ("a.b=1",)
    assert params["filename"].name == str(cluster_file)
    assert params["dry_run"] is True
    assert params["output"] == "json"
    assert params["profile"] == "prof"
    params["filename"].close()


def test_update_empty_values_clear_fields():
    params = _leaf_params(_call("cluster_update", admin_whitelist="", tags="", quirks=[])[0])
    assert params["admin"] == ""
    assert params["tags"] == ""
    assert params["quirk"] == ("",)

    params = _leaf_params(_call("project_update", quirks=[], disable_api_termination=False)[0])
    assert params["quirk"] == ("",)
    assert params["disable_api_termination"] is False


def test_destructive_tools_support_dry_run():
    for tool_name in ["project_delete", "cluster_delete", "user_delete", "netpeering_delete"]:
        params = _leaf_params(_call(tool_name, dry_run=True, **REQUIRED_ARGS.get(tool_name, {}))[0])
        assert params["dry_run"] is True
        assert params["force"] is True


def test_cluster_kubectl_forwards_args_verbatim_and_stdin():
    args, kwargs = _call(
        "cluster_kubectl",
        kubectl_args=["logs", "pod", "-c", "ctr", "-p"],
        cluster_name="c1", user="u", stdin="manifest", timeout=10,
    )
    params = _leaf_params(args)

    assert params["cluster_name"] == "c1"
    assert params["user"] == "u"
    assert params["args"] == ("logs", "pod", "-c", "ctr", "-p")
    assert kwargs["input"] == "manifest"
    assert kwargs["timeout"] == 10
    assert "stdin" not in kwargs


def test_nodepool_user_and_group_are_group_options():
    levels = _parse(_call("nodepool_list", cluster_name="c1", user="u", group="g")[0])
    nodepool_params = dict(levels)["nodepool"]
    assert nodepool_params["cluster_name"] == "c1"
    assert nodepool_params["user"] == "u"
    assert nodepool_params["group"] == "g"


def test_netpeering_user_and_group_are_group_options():
    for tool_name in ["netpeering_list", "netpeering_get", "netpeering_delete"]:
        levels = _parse(_call(tool_name, user="u", group="g", **REQUIRED_ARGS.get(tool_name, {}))[0])
        netpeering_params = dict(levels)["netpeering"]
        assert netpeering_params["user"] == "u"
        assert netpeering_params["group"] == "g"


def test_profile_add_replace_answers_confirmation():
    _, kwargs = _call("profile_add", region="eu-west-2", access_key="AK", secret_key="SK", replace=True)
    assert kwargs["input"] == "y\n"

    _, kwargs = _call("profile_add", region="eu-west-2", access_key="AK", secret_key="SK")
    assert kwargs["stdin"] == subprocess.DEVNULL


def test_every_cli_option_is_exposed():
    """Each functional option of each leaf command must be settable from at least one tool."""
    tool_params = set()
    for tool_name in _tool_names():
        tool = getattr(mcp_server, tool_name)
        tool_params.update(tool.__code__.co_varnames[:tool.__code__.co_argcount])

    aliases = {
        "admin": "admin_whitelist", "zone": "zones", "quirk": "quirks", "type": "shell",
        "all": "all_projects", "args": "kubectl_args", "output": None, "force": None,
    }

    missing = set()
    for path in _leaf_commands(cli):
        command = cli
        for name in path:
            command = command.commands[name]
        for param in command.params:
            name = aliases.get(param.name, param.name)
            if name is None or name in NOT_EXPOSED_PARAMS:
                continue
            if name not in tool_params:
                missing.add((path, param.name))

    assert not missing, f"CLI options without MCP equivalent: {sorted(missing)}"
