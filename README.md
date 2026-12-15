<div align="center">

# YakIndex

### Your codebase, mapped. Your AI agents, on the same page.

Local-first project intelligence for developers and coding agents.

[![Download](https://img.shields.io/badge/Download-Windows%20%7C%20Linux-167d70?style=for-the-badge)](https://github.com/MellowYAK/YakIndex/releases)
[![Preview](https://img.shields.io/badge/Status-Developer%20preview-orange?style=for-the-badge)](VER/VERSIONINFO.md)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)

[Download](https://github.com/MellowYAK/YakIndex/releases) ? [Quick start](#quick-start) ? [Connect an AI agent](#connect-an-ai-agent) ? [Documentation](docs/usage.md)

</div>

## Stop explaining your project from scratch

Every new coding session starts with the same costly ritual: scan the repository, rediscover its architecture, find the relevant functions and hope nothing important was missed. YakIndex keeps that knowledge on your machine, independently of the AI provider you use.

**Index once. Search precisely. Map functionality. Preserve working code.** Switch between coding agents without throwing away your project's accumulated knowledge.

YakIndex is a standalone application, not an AI model or a dependency on a particular coding assistant. It uses one local engine and one SQLite database for CLI, MCP, API and browser UI.

## What you can do

| | Capability |
|---|---|
| **Index** | Track files, languages, content hashes, revisions, renames and local changes. |
| **Explore** | Search source symbols and inspect directed code relationships and impact. |
| **Understand** | Let an external AI map capabilities, summarize files and add searchable categories, tags and aliases. |
| **Preserve** | Keep versioned capability records and content-addressed checkpoints of linked source files. |
| **Recover** | Compare and restore selected files with explicit confirmation and a safety checkpoint. |
| **Verify** | Separate source evidence, runtime test evidence, stale mappings and unreviewed coverage. |
| **Connect** | Use CLI or scoped MCP locally; opt into a loopback HTTP MCP server when needed. |

## One project memory, many clients

```mermaid
flowchart TD
    A["Coding agents / AI"] -->|MCP| E["YakIndex engine"]
    B["Developer / terminal"] -->|CLI| E
    C["Browser UI"] -->|Local API| E
    E --> D[("Local SQLite index and checkpoints")]
    E --> F["Registered project files"]
    F -->|Watcher and hash reconciliation| E
```

The machine handles filesystem scans, hashing, static extraction and retrieval. The AI handles interpretation of selected source ranges. The resulting knowledge stays with the project, rather than with a particular chat. No built-in model, API key, cloud account or MellowCodex installation is required for local structural indexing.

## Quick start

Download the [cross-platform preview ZIP](https://github.com/MellowYAK/YakIndex/releases), extract it and install. Requirements: **Python 3.12 x64 and Git**; installation downloads pinned dependencies. No Node.js is needed at runtime.

### Windows

Use the Python installer directly or Install-YakIndex.cmd. The native desktop shortcut does not require PowerShell scripts to be enabled.

```powershell
python install.py --python "C:\path\to\python.exe"
```

Double-click **YakIndex** on your desktop. The system tray controls the local engine, browser interface, CLI and optional MCP HTTP server. For terminal examples, choose **Open CLI** in the tray or use the installed environment's `yakindex.exe`.

### Linux

```sh
sh install.sh --python python3.12
```

Use the executable in the installed version's `venv/bin` directory. See [platform launch and removal instructions](docs/usage.md). Windows and Linux share the same engine; the Windows tray is platform-specific.

### Index your first project

```sh
yakindex init /path/to/project
yakindex projects
yakindex index ROOT_ID
yakindex status ROOT_ID
yakindex search ROOT_ID "authentication"
yakindex watch ROOT_ID
```

Replace `ROOT_ID` with the ID returned by registration. Run the watcher in its own terminal when you want continuous file observation. The CLI works without opening the browser or starting MCP HTTP.

## Connect an AI agent

```sh
yakindex agent-config --root ROOT_ID --role write
yakindex agent-instructions
```

Import the generated stdio configuration into a compatible local MCP client. New authenticated setups default to read + write. Explicit read-only grants remain available and existing saved roles are retained. Choose a persistent cumulative role: read-only, read + write (including index refresh), or full management (review, including read + write). No role switching is needed within the granted permissions. Restore still requires explicit confirmation. Put the [universal workflow](integration/AGENT_INSTRUCTIONS.md) into your project's `AGENTS.md` or agent instructions.

The workflow: search before editing, refresh after edits, review changed source hashes, update functional mapping and catalog annotations, then record version and verification evidence. A watcher is not an AI and does not automatically understand new functionality.

**Direct MCP clients (a13 candidate):** managed Streamable HTTP supports OAuth discovery, dynamic public client registration and PKCE. Start MCP with an explicit project scope. For local clients use the loopback endpoint. For cloud clients configure a reachable HTTPS origin and forward it to the MCP listener; no network exposure is created automatically. Copy the endpoint, connect in the client, then enter the browser pairing code in **Approve MCP connection** in the tray. See [direct OAuth](VER/DIRECT_MCP_OAUTH.md).

## Explore your project visually

Version 0.1.0a7 expands the existing graph into a project-wide network explorer with code and functional views, node expansion, directional relationship paths, filters, version history and defect context. The activity dashboard reports actual scan completion, changed files and pending current-hash functional review; the Windows tray signals observed indexing activity. A new `agent-init` command installs a marked workflow in `AGENTS.md` without replacing existing instructions.

![Actual YakIndex code explorer on a small test project](docs/images/code-map.png)

*Actual local code graph from an automated acceptance fixture. Arrows represent extracted relationships, not runtime execution.*

![Actual functional map with highlighted path](docs/images/functional-map.png)

*Recorded functional relationships, with a selected path highlighted. Functional nodes are connected to their source evidence.*

### Keep your agents accountable

```sh
yakindex agent-init ROOT_ID
yakindex call activity --root ROOT_ID
```

The first command installs the workflow once; the second reports observed activity. A source hash that changes after semantic review returns to pending coverage. The dashboard shows what the index actually recorded, not just an agent saying it did the work.

## Know exactly what changed

Open **About** in the browser UI or **About / version history** in the Windows tray. See the running product version, actual installation/build timestamps where available, and additions, fixes and changes by release. The same offline information is available via `yakindex about`.

## Connection ports

In Settings ? Connection ports or the Windows tray, set a manual port (1024?65535) or choose a random available port. The chosen value is saved until changed; no automatic randomization on each restart. UI/API changes take effect after engine restart; stop MCP before changing its port. The client token and scope remain intact on port-only changes. Update your tunnel origin if the endpoint changes. Both listeners remain loopback-only. CLI: `python -m yakindex.ports status` or `python -m yakindex.ports set --target mcp --mode random`.

## Complete local shutdown

**Exit YakIndex** in the Windows tray stops registered YakIndex services for the selected local database, including the UI/API, managed and standalone MCP, stdio sessions and filesystem watchers. It drains admitted work, verifies process exit and checks actual listener closure before hiding the tray icon. Pending queued jobs remain recorded. The same operation is available via `python -m yakindex.launcher stop`. External tunnel processes, browser windows, unrelated listeners and services belonging to separate databases are not terminated. External clients can independently restart their MCP sessions later; older unregistered standalone processes need their own shutdown.

## Honest boundaries

- Static relationships are not runtime traces. Unresolved or unsupported code stays visible rather than being silently declared understood.
- AI mapping requires an external model and explicit review; coverage is tracked per current source hash.
- Restore works at whole-file granularity, with size limits and safety checkpoints; it is not automatic function-level merging or Git checkout.
- Known protected filenames are excluded; ordinary files can still contain secrets. Use explicit root scope and keep credentials private.
- This is a developer preview, not a production certification. See [version and acceptance records](VER/VERSIONINFO.md) for actual platform and feature checks.

## Documentation

| Resource | Purpose |
|---|---|
| [Usage guide](docs/usage.md) | Installation, local state, lifecycle and recovery |
| [Agent workflow](integration/AGENT_INSTRUCTIONS.md) | Persistent instructions for coding agents |
| [Integration contract](integration/README.md) | CLI, MCP and API integration |
| [Changelog](CHANGELOG.md) | Additions, fixes and changes by version |
| [Release and evidence records](VER/VERSIONINFO.md) | Verified checks, limitations and release status |
| [Source decisions](docs/source-decisions.md) | Architecture and dependency decisions |

---

**Keep the knowledge. Change the agent. Build with context.**

## Project requirements and installation planning (a10)

Dependencies, Applications, Infrastructure, Configuration, and Project Versions now share the canonical index. Known Python, npm, Go, Cargo, .NET and container manifests are parsed locally and cached by SHA-256; local venv and direct node package metadata are observed without executing project code. A scoped agent can supplement missing details with `inventory_put` using the current fingerprint. `installation_manifest` exports known requirements and unresolved gaps, not an actual installation. Version evidence distinguishes source/document claims from observed installation; remote/latest/active claims are not inferred. Full reconciliation still hashes file bytes to catch same-size/same-mtime changes; unchanged manifest extraction, graph parsing and semantic review are reused. Auto-index uses native events and a periodic 60-second audit.


### Automatic source history
Every index reconciliation captures a SHA-256-deduplicated revision of in-scope regular files, independently of AI. New objects live beside the database in its .objects/sha256 directory; legacy inline objects remain readable. Project status and activity report COMPLETE/PARTIAL, gaps, exclusions, and checkpoint identity. Existing checkpoint tools compare and restore selected paths, including newer paths in a complete automatic revision. Back up the database and object directory together. Only captured bytes are recoverable; protected/excluded paths and files over 16 MiB are not promised. Explicit restore authorization and existing safety limits apply.

### a19 candidate recovery and storage management

The candidate branch contains managed registered-root watchers with persisted per-root opt-out and durable queue reconciliation. In Settings, verified backups include the SQLite database and content-addressed objects. A complete automatic revision can be reconstructed into a new directory. Pin checkpoints and preview conservative orphan collection; the exact preview confirmation is required before any removal. All retained history is protected. These local-owner operations are also available through the shared CLI; scoped MCP clients cannot perform global storage operations. Static restore impact hints never prove historical or runtime dependency completeness.

This is a candidate until Windows/Linux, UI, and installed-version acceptance are recorded. The active a18 release is not replaced by editing this document.


## Owner-local release operations (a34)

Install the new bundle into a new directory, keeping the old installation and the canonical data directory separate. To activate explicitly, run python upgrade.py --previous OLD_INSTALL --target NEW_INSTALL from the installed release (optionally --db PATH). Alternatively supply --activate-from OLD_INSTALL to the installer. This stops owned services, records a local backup before opening the new schema, and restores previously active services. The deployment journal is stored beside the database in deployment-journal. A recovery-required record is not acceptance: retain the backup and previous installation, and inspect the failed stage before continuing. The tool does not automatically overwrite live data or claim rollback compatibility. An uninstall refuses to stop a different active version. Use release/build.py --out STAGING --archive-dir ARCHIVE --clean-staging only when installation will be performed from the archived ZIP; the owned staging folder is removed after hash-confirmed archival.
