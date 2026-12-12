# Stage 2 - Graph engine gate, delta and query

Status: DONE
Base: b2e5bc817f46e598358647ecda245729c04b157d, main; Stage 1 self revision 2.
Development: 0.1.0.dev0; installed product: NONE.

Scope YI-03/05/06: one graph engine, Graphify first; inspect license and exact API, Windows ground truth fixture, deterministic code-only no network, incremental/delta, last-good generation, search and impact, self-map. If Graphify fails the documented gate, evaluate only the named alternative using the same fixture. No custom parser.

Acceptance: observed symbols and edges on Python, TS/JS, C#, PHP, PowerShell, unresolved dynamic references, binary/unknown, change/rename/delete; graph errors and prior generation preservation; measured time/memory; self graph. Record limitations, exact version/hash and notices. Never infer runtime verification from graph.

Staging: LocalAppData/YakIndex/dev/graphify-source, temporary upstream checkout solely for source and license review; owner YakIndex Stage 2, no publication. Install dependencies only in isolated YakIndex environment after inspection.
NEXT: Stage 3, functional schema, scoped batches and proposals, local API and real MCP client; no internal AI.
## Journal
[2026-12-12T15:45:25.6366739+02:00] STARTED - Graphify upstream discovery and temporary checkout
[2026-12-12T15:45:28.8208358+02:00] COMPLETED - upstream clone for inspection only; gate NOT_RUN.

[2026-12-12] PASS: exact dependency 0.9.129, pip check, six-language offline fixture 21 nodes/22 edges, 0 failed/0 skipped/0 tokens (41781fd14c6742149c164c57e9fcd32b). Dynamic target not resolved, documented.
PASS: real Windows delta fixture (162b20ee13ba4ea6b98f00a59d4979ac): rename/delete, FTS and impact, unchanged graph, simulated adapter read failure preserves last-good, live watcher changes. Binary remains inventory-only.
PASS: real self revision 4 (e06b3a732ee24ce3af108c3b893f36df): 25 assets, 65 nodes, 216 edges, 62 edges with unresolved endpoints; 8/11 cache hits, 3 extracted, 1.026s, peak working set 50,941,952 bytes, file range verified. Source paths bounded; no runtime claims. Periodic reconciliation is the one watcher; does not use OS event notification.
Remaining limitations: not a runtime call resolver; source-only extraction, configuration is inventoried but not parsed as graph; graph snapshot contains only latest good generation, attempts retained. No installed product yet.