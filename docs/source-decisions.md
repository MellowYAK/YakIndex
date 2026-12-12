# Source and license decisions

Stage 0, owner handoff 1.0. All external source projects remain read-only.

| Source | Observed identity | Decision |
|---|---|---|
| MellowCodex hub/context/inventory.py | commit 27d62fb9f79c948fd01407e6d35673e249d60122; SHA256 388541D165A94FAE3FB5E0C550A772BB3EE699BC2F4CF52028FD41CCD09A5854 | ADAPT behavior only: Git-aware enumeration, bounded root, abort on traversal failure, no following links/junctions. No root LICENSE file observed, so no source copied. |
| APC inc/project_map.php | SHA256 519E11C9399CCC0631CBD9EB4F8D5C7FE87F5242B153221903CF483AEA6BF73E; composer license proprietary | ADAPT behavior/contracts only. No copying. Read relevant anchors at Stage 1/4 before implementing. |
| Graphify-Labs/graphify | exact release/commit and licenses NOT_YET_VERIFIED | Candidate, Stage 2 gate; no parser implementation until selected and pinned. |
| Python stdlib + Git | Python 3.12.16, Git 2.55.0.windows.3 | KEEP, no third-party runtime dependencies at bootstrap. |
| MCP SDK, FastAPI, watchdog, React, Cytoscape | NOT_YET_VERIFIED | Candidate dependencies to lock at respective stages. No Node executable detected on PATH/common paths. |

No upstream proprietary source is incorporated. Reuse decisions will be extended with precise provenance as each stage requires it. Graphify selection and notices are mandatory before Stage 2 completion.
