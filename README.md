# YakIndex

Local-first project intelligence for Windows. Standalone product under development.

Current development version: 0.1.0.dev0. Bootstrap inventory only; no claim of a finished product.

Run the bootstrap inventory with Python 3.12 from the repository:

```powershell
$env:PYTHONPATH = "$PWD/src"
python -m yakindex.inventory .
```

The canonical state will live outside source roots. Roadmap and evidence: [VER](VER/VERSIONINFO.md). Source decisions: [source decisions](docs/source-decisions.md).
