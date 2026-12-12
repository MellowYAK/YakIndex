# YakIndex

Local-first project intelligence for Windows. Standalone product under development.

Development version: 0.1.0.dev0. Canonical structural inventory and SQLite history are implemented; graph, semantic analysis, MCP, GUI and packaging remain planned.

From the repository, use Python 3.12 and the source package:

```powershell
$env:PYTHONPATH = "$PWD/src"
$project = python -m yakindex init . --name YakIndex | ConvertFrom-Json
python -m yakindex index $project.id
python -m yakindex status $project.id
python -m yakindex files $project.id
```

The canonical SQLite database defaults to LocalAppData/YakIndex/index.sqlite3 on Windows. It must remain outside registered source roots. Use --db before a command to choose an alternate location (e.g. for isolated testing).

Coverage is bounded by explicitly registered roots; known protected files, link/junction targets and aggregate directories are not read. A hash-based structural inventory is not a functional or runtime verification.

Roadmap/evidence: [VER](VER/VERSIONINFO.md). Source decisions: [source decisions](docs/source-decisions.md).
