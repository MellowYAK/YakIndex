# YakIndex

Standalone local-first project intelligence, release candidate **0.1.0a35**. Windows and Linux are mandatory targets, one Python engine, SQLite database, React browser UI and external MCP interface. No MellowYak, MellowCodex, Guard, Qt or model runtime dependency.

## Install

Windows: use `python install.py --python "C:\path\to\python.exe"` or Install-YakIndex.cmd, then the native YakIndex.exe desktop shortcut. No execution-policy change required. The legacy PowerShell scripts are optional.


Extract the cross-platform release ZIP. Python 3.12 x64 (including venv/pip) and Git are prerequisites; network is required to download pinned dependencies. No Node.js is needed at runtime. Use the same wheel and installer on both systems.

Windows PowerShell (installation creates a per-user YakIndex desktop shortcut unless `-NoShortcut` is supplied):
```powershell
.\Install-YakIndex.ps1 -Python 'C:\path\to\python.exe'
& "$HOME\Applications\YakIndex\0.1.0a35\Start-YakIndex.ps1"
& "$HOME\Applications\YakIndex\0.1.0a35\Stop-YakIndex.ps1"
```

Double-click YakIndex on the desktop to start the local engine without opening the GUI. The Windows notification-area icon shows the actual engine version and state; its menu opens the GUI or CLI, starts/stops the engine, opens logs, refreshes status, or exits YakIndex. It controls only the authenticated local launcher instance. Owned lifecycle sessions are stopped through the authenticated shutdown mechanism; externally supervised clients must also be disconnected by their supervisor. No automatic Windows login startup.

Linux:
```sh
sh install.sh --python python3.12
sh "$HOME/.local/opt/YakIndex/0.1.0a35/start.sh"
sh "$HOME/.local/opt/YakIndex/0.1.0a35/stop.sh"
```

For headless Linux, add --no-browser and use an authorized local browser or appropriately protected connection. The launcher binds only 127.0.0.1; it does not expose a public service. The local run record holds a private session token; do not share it. Data lives outside source/installation roots (LOCALAPPDATA/YakIndex on Windows, XDG_DATA_HOME/YakIndex or ~/.local/share/YakIndex on Linux). Explicit removal preserves external state. Linux removal: run the installation's uninstall.py with an external Python and --confirm-remove; Windows uses Uninstall-YakIndex.ps1 -ConfirmRemove. Explicit side-by-side activation is supported. Back up first and retain the previous installed release.

## CLI, API and MCP

Use the installed virtual environment's yakindex, yakindex-mcp and yakindex-launch entry points. See yakindex --help, yakindex doctor and [integration contract](../integration/README.md).

Structural inventory, Graphify static graph, incremental cache, search, watcher, evidence-backed semantic proposals, capability version history and separate verification/acceptance. A static edge or external claim is not runtime proof.

Known limitations: semantic coverage is evidence-dependent; static graph and source review are not runtime execution proof. Dependency assessment supports bounded ecosystem-specific rules and reports unknowns. Rename/move matches are candidates, and some invalidation remains conservative at asset/root level. Historical versions without retained bytes are not recoverable. Portable knowledge is an isolated database copy, not a selective cross-database merge. Known secret filenames are excluded; arbitrary secrets inside ordinary files are not detected. Queued jobs can be cancelled; running atomic reconciliation finishes. Direct remote ChatGPT connector NOT_RUN. Windows and Linux runtime acceptance are tracked separately in [VER](../VER/VERSIONINFO.md). Customer acceptance pending.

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

## Project Brain and dependency inventory

Open Project Brain from the navigation menu. Capture proposed features, priorities, requirements, links and decisions without creating duplicate work. Roadmap ordering considers prerequisite links before pagination. Implementation, deployment and customer acceptance are separate evidence-derived states. The Manifest screen distinguishes declared constraints, locked versions, installed metadata, historical release evidence and unknown runtime observations. Filter by scope and target OS; use linked source and capability navigation. A manifest is a report, not an installation command.

## Incremental semantic review and agent continuity

Deep Intelligence shows source units, review state, graph resolution and impact history. Static evidence may be incomplete; reviewers must not invent descriptions or claim full coverage for unresolved units. Use the existing role-scoped MCP review operations and hash-bound source reads. Work Center provides project handoff, summary-only and changed-section exports. Keep the previous section fingerprints to request deltas; do not treat exported context as authorization to execute commands. A new session should use the same registered project identity and granted scope.

## Upgrade, recovery and release identity

Extract the new bundle. Install to a fresh directory outside the canonical data root with python install.py --python PYTHON --install-dir NEW_INSTALL --no-shortcut. Activate with python upgrade.py --previous OLD_INSTALL --target NEW_INSTALL, using --db PATH when necessary. The Windows PowerShell installer also accepts -ActivateFrom and -Db. Activation preserves prior service configuration and records a backup before schema access. Do not assume a prior binary is compatible with a migrated database. If activation fails, retain both installations and the backup, inspect the deployment journal and use explicit owner-local recovery. Never blindly overwrite the live SQLite database.

About displays the installed wheel digest, commit, build and installation times, and a bounded local activation journal. The journal is historical evidence, not a live health check or customer acceptance. Owner-local backup_export and backup_verify support recovery; backup_knowledge_materialize creates a separate portable knowledge copy, not an automatic live replacement. Portable exports contain private source and semantic content, so store them securely; credentials and local runtime activation are not transported. Windows activation and Linux runtime/customer acceptance are distinct; a shared bundle does not prove Linux runtime acceptance.

## 0.1.0a36 ? Universal intelligence expansion

- Expanded offline grammar catalog with partial recovery and explicit unsupported cases.
- Added cross-file symbol relocation candidates with exact and structural matching, ambiguity and bounded-window reporting.
- Added manifest adapters and ecosystem-specific version comparison, with conditional and unsupported cases separated.
- Added selective transactional import from a verified backup, source-to-target mapping, conflict preview and durable provenance. Imported reviews are candidates, not confirmed local evidence.
- Schema 30. No live project indexing or customer acceptance is implied by installation.

Use language_coverage, symbol_relocations and knowledge_import_history for scoped reads. Selective merge is an owner operation through Settings or CLI; preview and explicit selection precede apply. Never infer complete semantics, runtime compatibility or confirmation from candidates.

## 0.1.0a37 - Universal intelligence continuation

- Source-bound lexical and structural facts with compiler-derived Python symbol bindings, named grammar-node coverage, and scoped API/MCP and UI access.
- Body-only and edited-signature relocation candidate passes, including moves where addition precedes removal.
- Transitive constraint evidence from installed package metadata in the same indexed environment/scope.
- Transactional additive inventory metadata and exact-basis localized metadata transfer, duplicate prevention, conflict preservation and dependency audit.
- Existing schema 30 retained. Source and runtime evidence remain distinct. No automatic execution of project code or foreign review confirmation.

Use semantic_facts with asset ID, current hash and optional source line range. Imported inventory descriptions and translations never replace conflicting local values. Reimporting previously selected features can reconcile previously unavailable prerequisite links.

## 0.1.0a38 - Actionable knowledge continuity

- Source-bound imported capability proposals use the existing semantic review workflow when all source links map to current exact hashes.
- Historical capability versions and evidence are individually selectable and preserved with provenance, without inheriting local verification status.
- Imported semantic reviews can populate an editable draft without transferring classification, capability identifiers or approval.
- Schema 30 retained; no background execution or automatic foreign runtime confirmation.
