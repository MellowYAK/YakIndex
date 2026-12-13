# YakIndex

Standalone local-first project intelligence, development preview **0.1.0a9**. Windows and Linux are mandatory targets, one Python engine, SQLite database, React browser UI and external MCP interface. No MellowYak, MellowCodex, Guard, Qt or model runtime dependency.

## Install

Windows: use `python install.py --python "C:\path\to\python.exe"` or Install-YakIndex.cmd, then the native YakIndex.exe desktop shortcut. No execution-policy change required. The legacy PowerShell scripts are optional.


Extract the cross-platform release ZIP. Python 3.12 x64 (including venv/pip) and Git are prerequisites; network is required to download pinned dependencies. No Node.js is needed at runtime. Use the same wheel and installer on both systems.

Windows PowerShell (installation creates a per-user YakIndex desktop shortcut unless `-NoShortcut` is supplied):
```powershell
.\Install-YakIndex.ps1 -Python 'C:\path\to\python.exe'
& "$env:LOCALAPPDATA\YakIndex\app\0.1.0a9\Start-YakIndex.ps1"
& "$env:LOCALAPPDATA\YakIndex\app\0.1.0a9\Stop-YakIndex.ps1"
```

Double-click YakIndex on the desktop to start the local engine without opening the GUI. The Windows notification-area icon shows the actual engine version and state; its menu opens the GUI or CLI, starts/stops the engine, opens logs, refreshes status, or exits YakIndex. It controls only the authenticated local launcher instance. Independent CLI/MCP processes remain available without the tray and are not killed by it. No automatic Windows login startup.

Linux:
```sh
sh install.sh --python python3.12
sh "${XDG_DATA_HOME:-$HOME/.local/share}/YakIndex/app/0.1.0a9/start.sh"
sh "${XDG_DATA_HOME:-$HOME/.local/share}/YakIndex/app/0.1.0a9/stop.sh"
```

For headless Linux, add --no-browser and use an authorized local browser or appropriately protected connection. The launcher binds only 127.0.0.1; it does not expose a public service. The local run record holds a private session token; do not share it. Data lives outside source/installation roots (LOCALAPPDATA/YakIndex on Windows, XDG_DATA_HOME/YakIndex or ~/.local/share/YakIndex on Linux). Explicit removal preserves external state. Linux removal: run the installation's uninstall.py with an external Python and --confirm-remove; Windows uses Uninstall-YakIndex.ps1 -ConfirmRemove. No automatic upgrade. Back up first.

## CLI, API and MCP

Use the installed virtual environment's yakindex, yakindex-mcp and yakindex-launch entry points. See yakindex --help, yakindex doctor and [integration contract](../integration/README.md).

Structural inventory, Graphify static graph, incremental cache, search, watcher, evidence-backed semantic proposals, capability version history and separate verification/acceptance. A static edge or external claim is not runtime proof.

Preview limitations: flat paginated file list, advanced ownership/consumer fields, nested capability editing, full version diffs, full semantic coverage and individually granular control evidence remain incomplete. Known secret filenames are excluded; arbitrary secrets inside ordinary files are not detected. Queued jobs can be cancelled; running atomic reconciliation finishes. Direct remote ChatGPT connector NOT_RUN. Windows and Linux runtime acceptance are tracked separately in [VER](../VER/VERSIONINFO.md). Customer acceptance pending.

Source/license decisions: [docs](source-decisions.md).

## Universal agent setup

Copy [agent instructions](../integration/AGENT_INSTRUCTIONS.md) into project instructions, AGENTS.md, or a chat. Use the headless CLI or scoped MCP without starting the graphical UI.

## Checkpoints and recovery
New capability versions capture linked files by hash in the canonical SQLite database. Use `yakindex call checkpoint_create --root ROOT --args-file args.json` (JSON: `{"label":"Known good"}`), `checkpoints_list`, `checkpoint_compare`, and `checkpoint_restore` with explicit paths and the exact confirmation from a fresh comparison. Restore replaces whole selected files only and writes a safety checkpoint before changing source. Historical versions without captured bytes cannot be assumed restorable. Limits: 2,000 files, 16 MiB/file, 128 MiB/checkpoint; excluded aggregates and protected files not captured. Stop concurrent editors, refresh index and rerun runtime tests after restore. Git commit/branch metadata is captured, but automatic Git commit/branch checkout and function-level merges are not implemented.

Languages are identified by extension/name; structural parser coverage varies. Recognized ignored dependency/toolchain caches are represented as aggregates when no visible or tracked files are inside. Unknown files remain inventoried.

## Optional managed MCP HTTP server
MCP HTTP is OFF by default and never starts with the engine automatically. In Windows tray choose Start MCP server (first time choose allowed projects and role), Stop MCP server, or MCP settings. Copy endpoint URL or open the configuration folder. Local CLI/API/GUI keep working when MCP HTTP is stopped. Linux or headless: `yakindex-mcp-control configure --root UUID --role read` (repeat root for explicit scope, default port 8766), then `yakindex-mcp-control start`, `status`, `stop`. Configuration file `<db>.mcp-config.json` contains the private bearer token; do not share it except with your authorized connector. Reconfiguring rotates it. The listener is loopback only, separate owner control token cannot be used by clients. Engine stop/exit also stops the managed listener. Stdio clients started by external local tools are independent and must be disconnected in those tools. No automatic public network route.

## Project activity and agent onboarding
Use `yakindex agent-init ROOT_ID` once to install the marked AGENTS.md workflow (preserves existing instructions). Run `yakindex watch ROOT_ID` for automatic file changes or start watcher in Projects. The Projects screen polls actual local scan progress, last indexed changes, last semantic/catalog review and current-hash coverage. The tray alternates icons on running scans or recent recorded changes; stale/unconfirmed scan records are not represented as success. Agents still need to perform semantic mapping using MCP/CLI. `yakindex call activity --root ROOT_ID` and `yakindex_activity` expose scope-bound status.

## Product version history
Open About in the browser UI or tray; `yakindex about` prints the bundled release notes and local installed markers. Build and installation times are distinct. Unknown historical dates are not fabricated.
