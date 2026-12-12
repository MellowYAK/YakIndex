# YakIndex

Standalone local-first project intelligence for Windows, preview **0.1.0a2**. No MellowYak, MellowCodex, Guard, Qt or model runtime dependency.

## Install and start (Windows)
Download/extract the release ZIP. Python 3.12 x64 and Git are prerequisites. The installer verifies the bundled artifact manifest and installs the exact dependency lock into an isolated venv. Network is used only to obtain dependencies.

```powershell
.\Install-YakIndex.ps1 -Python 'C:\path\to\python.exe'
& "$env:LOCALAPPDATA\YakIndex\app\0.1.0a2\Start-YakIndex.ps1"
& "$env:LOCALAPPDATA\YakIndex\app\0.1.0a2\Stop-YakIndex.ps1"
```

Use -InstallDir to choose a new installation directory. The launcher binds only 127.0.0.1 and opens the local browser with a random session token. The database defaults to LocalAppData/YakIndex/index.sqlite3, outside source and installed version directories. Uninstall explicitly with -ConfirmRemove; data outside the installation is retained. No automatic upgrade, no deletion of old installations. Back up first.

## CLI and MCP
The installed venv exposes yakindex.exe, yakindex-mcp.exe and yakindex-launch.exe. See `yakindex --help`, `yakindex doctor`, and [integration contract](integration/README.md) for the versioned API and external AI flow.

Structural inventory, Graphify static graph, incremental cache, search, watcher, evidence-backed semantic proposals, immutable capability versions and separate verification/customer acceptance are implemented. A static edge or external claim is not runtime proof.

Preview limitations: flat paginated file list, advanced ownership/consumer fields, nested capability editing, full version diffs, full semantic coverage and individually granular control evidence remain incomplete. Known secret filenames are excluded; arbitrary secrets inside ordinary files are not detected. Queued jobs can be cancelled; running atomic reconciliation completes safely. Direct remote ChatGPT connector is NOT_RUN; local SDK MCP transport was exercised. No public listener. Customer acceptance pending.

Roadmap and evidence: [VER](VER/VERSIONINFO.md). Source/license decisions: [docs](docs/source-decisions.md).
