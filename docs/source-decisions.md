# Source and license decisions

Stage 0, owner handoff 1.0. All external source projects remain read-only.

| Source | Observed identity | Decision |
|---|---|---|
| MellowCodex hub/context/inventory.py | commit 27d62fb9f79c948fd01407e6d35673e249d60122; SHA256 388541D165A94FAE3FB5E0C550A772BB3EE699BC2F4CF52028FD41CCD09A5854 | ADAPT behavior only: Git-aware enumeration, bounded root, abort on traversal failure, no following links/junctions. No root LICENSE file observed, so no source copied. |
| APC inc/project_map.php | SHA256 519E11C9399CCC0631CBD9EB4F8D5C7FE87F5242B153221903CF483AEA6BF73E; composer license proprietary | ADAPT behavior/contracts only. No copying. Read relevant anchors at Stage 1/4 before implementing. |
| Graphify-Labs/graphify | graphifyy 0.9.129; wheel extract.py SHA256 5a1c1208694768d76aefc1ef3879281e654271152d0875ffe77ab4f925dde6f0; inspected v8 upstream 464e551a0dea57f821965c5b2085ab0aa99dfc53 | KEEP dependency only; Apache-2.0 and MIT notices preserved. Offline static extraction verified; no fork or second engine. Wheel is runtime authority (checkout hash differs). |
| Python stdlib + Git | Python 3.12.16, Git 2.55.0.windows.3 | KEEP, no third-party runtime dependencies at bootstrap. |
| MCP SDK, FastAPI, watchdog, React, Cytoscape | NOT_YET_VERIFIED | Candidate dependencies to lock at respective stages. No Node executable detected on PATH/common paths. |

No upstream proprietary source is incorporated. Reuse decisions will be extended with precise provenance as each stage requires it. Graphify selection and notices are mandatory before Stage 2 completion.

Stage 2 watcher: KEEP one periodic Git/FS reconciliation loop, no Graphify watcher. SQLite FTS5 search, incoming traversal. Graphify derived cache is external to repo; canonical graph is SQLite. Unresolved dynamic calls may be absent; unknown endpoints counted. No runtime capability claims.
Stage 3: ADAPT APC living_manual_v2 hash 945B873A76993C1D225C6433879286A26B6A8724A879346E6104C1C181B4E1A5 (feature grouping/correlation dedup) and Codex component_analysis hash 871951A40BD51F09108678268E5AC5346E4F45DC3A6CABDC587BA29D287B7472 (bounded source evidence). KEEP official MCP SDK 2.3.0, FastAPI 0.168.0, Uvicorn 0.56.0, exact dependency lock. No internal agent.
Stage 4: ADAPT APC verified_capabilities.php SHA256 A6D3E24B4DAAA54A36875EBAAD0378E60814816AA53FF6D57D353E5F209D38C2 and Codex verifier.py E738F80E0CCDEAB52D46071889F1E5B153E59C42A2E32010445AFB2BB592A272: version lineage, separate actual evidence, explicit states; no copied code or execution engine.

Owner extension: KEEP watchdog 6.0.0 as native event provider (Windows ReadDirectoryChangesW/Linux inotify backends). Use it only for scoped event journal, retain canonical periodic reconciliation and one Graphify engine. Event metadata is not a captured content hash; excluded aggregates and protected content remain excluded. Package installed in dev venv and pip check passed.

APC search/enrichment extension: observed project_map.php lines 985+, 1099-1101, 1278 and 1473-1483 (SHA256 519E11C9399CCC0631CBD9EB4F8D5C7FE87F5242B153221903CF483AEA6BF73E). ADAPT source-hash-bound labels, aliases, keywords and short summaries into canonical SQLite FTS5; no proprietary PHP copied.


## Bundled grammar expansion

Tree-sitter language pack 0.13.0 is pinned as a local compiled grammar provider (MIT/Apache-compatible package and bundled grammar licenses, see installed distribution notices). Its prebuilt Windows and Linux wheels contain grammars rather than downloading them at parse time. Existing per-language parsers retain priority; unsupported or ambiguous dialects remain explicit review gaps. Structural grammar recognition does not imply complete semantic or runtime verification.
