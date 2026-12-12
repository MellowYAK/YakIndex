# YakIndex

Standalone local-first project intelligence, development preview **0.1.0a4**. Windows and Linux are mandatory targets, one Python engine, SQLite database, React browser UI and external MCP interface. No MellowYak, MellowCodex, Guard, Qt or model runtime dependency.

## Install

Extract the cross-platform release ZIP. Python 3.12 x64 (including venv/pip) and Git are prerequisites; network is required to download pinned dependencies. No Node.js is needed at runtime. Use the same wheel and installer on both systems.

Windows PowerShell (installation creates a per-user YakIndex desktop shortcut unless `-NoShortcut` is supplied):
```powershell
.\Install-YakIndex.ps1 -Python 'C:\path\to\python.exe'
& "$env:LOCALAPPDATA\YakIndex\app\0.1.0a4\Start-YakIndex.ps1"
& "$env:LOCALAPPDATA\YakIndex\app\0.1.0a4\Stop-YakIndex.ps1"
```

Double-click YakIndex on the desktop to start the local engine without opening the GUI. The Windows notification-area icon shows the actual engine version and state; its menu opens the GUI or CLI, starts/stops the engine, opens logs, refreshes status, or exits YakIndex. It controls only the authenticated local launcher instance. Independent CLI/MCP processes remain available without the tray and are not killed by it. No automatic Windows login startup.

Linux:
```sh
sh install.sh --python python3.12
sh "${XDG_DATA_HOME:-$HOME/.local/share}/YakIndex/app/0.1.0a4/start.sh"
sh "${XDG_DATA_HOME:-$HOME/.local/share}/YakIndex/app/0.1.0a4/stop.sh"
```

For headless Linux, add --no-browser and use an authorized local browser or appropriately protected connection. The launcher binds only 127.0.0.1; it does not expose a public service. The local run record holds a private session token; do not share it. Data lives outside source/installation roots (LOCALAPPDATA/YakIndex on Windows, XDG_DATA_HOME/YakIndex or ~/.local/share/YakIndex on Linux). Explicit removal preserves external state. Linux removal: run the installation's uninstall.py with an external Python and --confirm-remove; Windows uses Uninstall-YakIndex.ps1 -ConfirmRemove. No automatic upgrade. Back up first.

## CLI, API and MCP

Use the installed virtual environment's yakindex, yakindex-mcp and yakindex-launch entry points. See yakindex --help, yakindex doctor and [integration contract](integration/README.md).

Structural inventory, Graphify static graph, incremental cache, search, watcher, evidence-backed semantic proposals, capability version history and separate verification/acceptance. A static edge or external claim is not runtime proof.

Preview limitations: flat paginated file list, advanced ownership/consumer fields, nested capability editing, full version diffs, full semantic coverage and individually granular control evidence remain incomplete. Known secret filenames are excluded; arbitrary secrets inside ordinary files are not detected. Queued jobs can be cancelled; running atomic reconciliation finishes. Direct remote ChatGPT connector NOT_RUN. Windows and Linux runtime acceptance are tracked separately in [VER](VER/VERSIONINFO.md). Customer acceptance pending.

Source/license decisions: [docs](docs/source-decisions.md).

## Universal agent setup

Copy [agent instructions](integration/AGENT_INSTRUCTIONS.md) into project instructions, AGENTS.md, or a chat. Use the headless CLI or scoped MCP without starting the graphical UI.
