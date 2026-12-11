# MCP Server

Copy the text below into a new conversation with an AI agent that can run commands on your machine (Cursor in Agent mode, Claude Code…).

````text
Install the oks-cli MCP server on this machine and register it in the MCP client you are running in.
oks-cli is the CLI of OUTSCALE Kubernetes Service (https://github.com/outscale/oks-cli). Its MCP server
exposes every oks-cli command as a tool, and runs over stdio with: <python> -m oks_cli.mcp_server

Rules:
- Show me each change (installed package, edited file) before applying it.
- Never ask me for access keys, secret keys or passwords, and never print secrets found in config files.
- Do not enable automatic approval of the oks-cli tools.

1. Prerequisites
   - Detect my OS. Commands below are for bash/zsh; use PowerShell equivalents on Windows.
   - Find a Python 3.10+ interpreter and its absolute path:
     python -c "import sys; print(sys.version); print(sys.executable)"
     Prefer the interpreter where oks-cli is already installed, if any.
     On Windows, if `python` opens the Microsoft Store, tell me to disable the python.exe / python3.exe
     aliases in Settings > Apps > Advanced app settings > App execution aliases.
   - Check that kubectl is installed (kubectl version --client) and note its directory. If it is missing,
     propose to install it (Windows: winget install -e --id Kubernetes.kubectl; macOS: brew install kubectl).

2. Install oks-cli with the MCP server, using that interpreter:
     <python> -m pip install "oks-cli[mcp]"
   If pip prints "does not provide the extra 'mcp'", the PyPI version has no MCP server yet: install from
   GitHub instead (requires git):
     <python> -m pip install --force-reinstall "oks-cli[mcp] @ git+https://github.com/outscale/oks-cli.git"
   Then check the installation; it must print "ok":
     <python> -c "import oks_cli.mcp_server; print('ok')"

3. Profile
   Run `oks-cli profile list`. If there is no profile, ask me to run this command myself and wait:
     oks-cli profile add --access-key <AK> --secret-key <SK> --region eu-west-2
   Regions: eu-west-2 or cloudgouv-eu-west-1.

4. Register the server in the client, with the ABSOLUTE path of the interpreter (GUI apps do not load my
   shell profile, so a bare "python" may be another interpreter). Add the entry to the existing file and keep
   the other servers unchanged.
   - Cursor: ~/.cursor/mcp.json (Windows: %USERPROFILE%\.cursor\mcp.json)
       {"mcpServers": {"oks-cli": {"command": "<python>", "args": ["-m", "oks_cli.mcp_server"]}}}
   - Claude Desktop: claude_desktop_config.json (Windows: %APPDATA%\Claude\claude_desktop_config.json),
     same block as Cursor.
   - Claude Code: claude mcp add oks-cli --scope user -- <python> -m oks_cli.mcp_server
   - OpenCode: ~/.config/opencode/opencode.json
       {"mcp": {"oks-cli": {"type": "local", "command": ["<python>", "-m", "oks_cli.mcp_server"], "enabled": true}}}
   macOS/Linux: if the kubectl directory is not in /usr/bin:/bin, add an "env" block to the Cursor/Claude
   entry: {"PATH": "<kubectl directory>:/usr/bin:/bin"}.
   Windows: double every backslash in JSON paths (C:\\Users\\...), and do not set PATH in "env".
   Make sure the edited file is still valid JSON.

5. Check and finish
   - Start the server for a few seconds to check it does not crash: <python> -m oks_cli.mcp_server
     (it waits silently on stdin; stop it).
   - Tell me how to enable it: in Cursor, Settings > MCP (or Tools & MCP), then enable "oks-cli"
     (Developer: Reload Window if it does not show up); in other clients, restart the client.
   - Once it is enabled, call the "version" tool to confirm it works.
   - Remind me that tools such as project_delete, cluster_delete, cluster_upgrade, nodepool_delete,
     netpeering_delete, user_delete and cluster_kubectl act on real resources without confirmation prompt,
     so I must review each tool call before approving it.
````
