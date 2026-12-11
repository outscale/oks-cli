# MCP Server

`oks-cli` ships a [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server. It exposes every `oks-cli` command as a tool that an AI client (Cursor, Claude Code, Claude Desktop, OpenCode…) can call on your behalf: list projects, create a cluster, run `kubectl`, etc.

- [Installation](#installation)
- [Client setup](#client-setup)
- [How it works](#how-it-works)
- [Tools](#tools)
- [Safety](#safety)
- [Limitations](#limitations)
- [Troubleshooting](#troubleshooting)
- [Development](#development)

## Installation

Requirements: Python 3.10+, and `kubectl` in the `PATH` for the `cluster_kubectl`, `nodepool_*` and `netpeering_*` tools.

1. Install `oks-cli` with the `mcp` extra:

   ```bash
   pip install "oks-cli[mcp]"
   # or, from a local checkout:
   pip install -e ".[mcp]"
   ```

2. Configure at least one profile. The server uses the credentials stored by `oks-cli`:

   ```bash
   oks-cli profile add --access-key <AK> --secret-key <SK> --region eu-west-2
   ```

3. Check that the server starts:

   ```bash
   oks-cli-mcp                    # console script
   python -m oks_cli.mcp_server   # module form, same server
   ```

   It waits silently for a client on stdin: stop it with `Ctrl+C`.

## Client setup

Every client needs the same information: the command that starts the server, and its arguments. Use the **absolute path of the Python interpreter** where `oks-cli[mcp]` is installed (`which python` in a shell where `oks-cli` works): GUI applications started from the Dock or a desktop launcher do not load your shell profile, so `python` alone may resolve to another interpreter (pyenv, virtualenv, conda…).

### Cursor

Add the server to `~/.cursor/mcp.json` (all projects) or to `.cursor/mcp.json` at the root of a project (that project only):

```json
{
  "mcpServers": {
    "oks-cli": {
      "command": "/absolute/path/to/python",
      "args": ["-m", "oks_cli.mcp_server"],
      "env": {
        "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
      }
    }
  }
}
```

`env.PATH` must contain the directory of `kubectl`. If the file already declares other servers, add `oks-cli` inside the existing `mcpServers` object.

Then open **Cursor Settings → MCP** (or **Tools & MCP**), and enable `oks-cli`: a green dot and the tool list appear. If it does not show up, run **Developer: Reload Window**. Server logs are in the **Output** panel, **MCP** channel.

### Claude Code

This repository ships a project-scoped config in [`.mcp.json`](../.mcp.json), shared with every contributor. Claude Code asks you to approve it the first time you open the repository, and after each change of the file.

To register the server for all your projects instead:

```bash
claude mcp add oks-cli --scope user -- /absolute/path/to/python -m oks_cli.mcp_server
```

Tools then appear prefixed as `mcp__oks-cli__<tool_name>`, e.g. `mcp__oks-cli__cluster_list`.

### Claude Desktop

In **Settings → Developer → Edit Config**, add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "oks-cli": {
      "command": "/absolute/path/to/python",
      "args": ["-m", "oks_cli.mcp_server"]
    }
  }
}
```

### OpenCode

In `opencode.json` (project) or `~/.config/opencode/opencode.json` (global):

```json
{
  "mcp": {
    "oks-cli": {
      "type": "local",
      "command": ["/absolute/path/to/python", "-m", "oks_cli.mcp_server"],
      "enabled": true
    }
  }
}
```

Restart the client after editing its configuration.

### Selecting a profile

Every tool that calls the OKS API takes an optional `profile` argument. To change the default profile for the whole server, set `OKS_PROFILE` in the `env` block of the client configuration.

## How it works

The server is [`oks_cli/mcp_server.py`](../oks_cli/mcp_server.py), built with [FastMCP](https://github.com/modelcontextprotocol/python-sdk).

- **Each tool runs an `oks-cli` command.** A tool builds the argument list and runs it with the server's own interpreter (`python -m oks_cli.main`), so the server always drives the `oks-cli` installed next to it. There is no separate logic: a tool behaves exactly like the matching command.
- **Results are JSON.** Tools pass `--output json` whenever the command supports it. Exceptions: `cluster_kubeconfig` returns YAML by default, `cluster_kubectl` returns kubectl's raw output, and `nodepool_list`, `cache_kubeconfigs`, `version` and `fullhelp` return text.
- **Errors are returned, not raised.** When a command fails, the tool returns `{"error": "<message>"}` so the model can read the failure and react.
- **Commands never prompt.** The client and the server talk JSON-RPC over stdin/stdout, so commands get no stdin. Destructive tools pass `--force`, and a command that would still ask something (OTP code, unknown project…) fails instead of hanging.
- **Commands time out after 300 seconds.** `cluster_kubectl` accepts a custom `timeout`.
- **Default project and cluster.** `project_name` and `cluster_name` are optional, as in the CLI: when omitted, the default set by `project_login` / `cluster_login` (or `oks-cli project login` / `cluster login`) is used. This default is stored per profile in the `oks-cli` configuration, so it is shared with your terminal.
- **Files are local to the server.** `filename` arguments are paths on the machine running the server; use absolute paths.

## Tools

The server exposes 42 tools, one per `oks-cli` command. Tool arguments map to the command options (`--cluster-name` → `cluster_name`, `--dry-run` → `dry_run`…); see each tool's description in your client, or `oks-cli <command> --help`, for the details.

| Category | Tools |
|---|---|
| Project | `project_list`, `project_get`, `project_create`, `project_update`, `project_delete`, `project_login`, `project_logout`, `project_quotas`, `project_snapshots`, `project_publicips`, `project_nets` |
| Cluster | `cluster_list`, `cluster_get`, `cluster_create`, `cluster_update`, `cluster_upgrade`, `cluster_delete`, `cluster_login`, `cluster_logout`, `cluster_kubeconfig`, `cluster_kubectl` |
| Nodepool | `nodepool_list`, `nodepool_create`, `nodepool_delete` |
| NetPeering | `netpeering_list`, `netpeering_get`, `netpeering_create`, `netpeering_delete` |
| EIM users | `user_list`, `user_types`, `user_create`, `user_delete` |
| Quotas | `quotas_get` |
| Profiles | `profile_list`, `profile_add`, `profile_update`, `profile_delete` |
| Cache | `cache_kubeconfigs`, `cache_clear` |
| Misc | `version`, `fullhelp`, `install_completion` |

A few arguments behave differently from their CLI option:

- **Lists instead of repeated options**: `zones`, `quirks` and `set_fields` take a list, e.g. `zones=["eu-west-2a", "eu-west-2b"]`.
- **Clearing values on update**: in `cluster_update` and `project_update`, an empty string clears `tags`, `admin_whitelist` and the admission plugins, and an empty list clears `quirks`.
- **`cluster_kubectl`**: `kubectl_args` is passed verbatim to kubectl, e.g. `["get", "pods", "-A", "-o", "json"]`. Use `stdin` to pipe a manifest with `["apply", "-f", "-"]`.
- **`profile_add`**: fails if the profile already exists, unless `replace=True`.
- **`user_create`**: valid values for `user_type` are returned by `user_types`.

## Safety

The model can create and delete real cloud resources. **Keep manual approval of tool calls enabled in your client**, at least for these tools:

| Tool | Effect |
|---|---|
| `project_delete`, `cluster_delete`, `nodepool_delete`, `netpeering_delete`, `user_delete` | Deletes the resource. Except for `nodepool_delete`, `dry_run=True` checks the target without deleting it. |
| `cluster_upgrade` | Upgrades Kubernetes; there is no downgrade. |
| `cluster_kubectl` | Can modify or delete any Kubernetes resource of the cluster. |
| `netpeering_create` | Connects the networks of two projects. |
| `profile_delete`, `cache_clear` | Deletes local `oks-cli` configuration or cache. |

These tools run with `--force`: the CLI confirmation prompt is skipped, so approving the tool call in your client is the only confirmation.

Credentials:

- `profile_add` takes access keys or passwords as arguments: they go through the model context and the client's logs. Prefer running `oks-cli profile add` in a terminal.
- `user_create` and `cluster_kubeconfig` return credentials (EIM keys, client certificates) to the model.
- `profile_list` never returns credentials.

## Limitations

- **No interactive or streaming kubectl commands**: `exec -it`, `edit`, `port-forward`, `logs -f`, `get -w` either fail or run until the timeout.
- **No watch mode**: `--watch` is not exposed, call `project_list` / `cluster_list` again to follow a status.
- **Table-only options are not exposed**: `--plain`, `--msword`, `--uuid`, as well as the deprecated `--deleted` and `--verbose`.
- **Cluster creation without profile**: the interactive flow of `oks-cli cluster create` (profile and project creation wizard) is not available; create the profile and the project first.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| The server does not start, `No module named 'mcp'` | The client uses another interpreter. Set `command` to the absolute path of the Python where `oks-cli[mcp]` is installed. |
| `No module named 'oks_cli.mcp_server'` | The installed `oks-cli` has no MCP server. Upgrade it; with an editable install (`pip install -e`), check out a branch that contains `oks_cli/mcp_server.py`. |
| `kubectl` not found in `cluster_kubectl`, `nodepool_*` or `netpeering_*` | Add the directory of `kubectl` to `env.PATH` in the client configuration. |
| `Profile <name> does not exist` | Create it with `oks-cli profile add`, or check `profile_list`. |
| `--project-name must be specified, or a default project must be set` | Pass `project_name`, or call `project_login` first. |
| A kubectl tool times out on a cluster | Your public IP may not be in the cluster's `admin_whitelist`: update it with `cluster_update(admin_whitelist="my-ip")` (this replaces the whole list). |

## Development

The tools are tested in [`tests/test_mcp_server.py`](../tests/test_mcp_server.py), without network access: each tool is called with `subprocess.run` mocked, and the generated arguments are parsed by the real Click CLI.

The tests also fail when a CLI command or option has no MCP equivalent. When you add a command or an option to `oks-cli`, add or update the matching tool in `oks_cli/mcp_server.py`.

```bash
pip install -e ".[dev]"
pytest tests/test_mcp_server.py
```
