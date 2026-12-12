# Stage 1 - Workspace, inventory, storage

Status: DONE
Base: a1424de807675e3d03b1ae98bc0e6bcbae48c301, main
Development: 0.1.0.dev0; installed product: NONE.
Scope YI-01/02/04: registration, immutable IDs, canonical SQLite outside source roots, asset hashes, rename/delete evidence, exclusion and unreadable handling, basic CLI, restart.
Acceptance: independent inventory comparison incl. empty/unknown/binary assets; protected content excluded; same-size/mtime change; observed rename/deletion; actual locked file not deleted; restart and self indexing.
Source: APC stable registry and hash refresh reviewed (task 2be259f91b6b4b43abd18dc9401cff66); adapt identity/provenance, reject mtime+size cache, no code copied. Codex contracts SHA256 662BE3768082388B6FA490FFED5CDD7D40B2AB089F6CF615A02FDDC8ED47F77B: evidence separation only, no parser.
Previous combined command was rejected before task admission; no write or replay assumed.
NEXT: Stage 2 Graphify technical/license gate, one engine, graph adapter, delta and query.
## Journal
[2026-12-12T15:40:14.3559532+02:00] STARTED - Stage 1 inventory and storage
[2026-12-12T15:40:14.4516641+02:00] COMPLETED - inventory source written, verification pending. NEXT storage and service.
[2026-12-12T15:41:17.6915192+02:00] COMPLETED - storage, workspace and service written; runtime NOT_RUN. NEXT CLI and acceptance.
[2026-12-12T15:42:15.7577122+02:00] COMPLETED - actual Windows lifecycle fixture passed. NEXT CLI self-index and commit.
[2026-12-12T15:43:29.9679105+02:00] COMPLETED - live self-index through CLI, independent Git manifest 16/16; canonical SQLite outside repo; CLI reopened DB. Task 1420245c83aa42d28bf5ea171abd6abf passed fixture.
[2026-12-12T15:44:19.3014464+02:00] COMPLETED - reviewed self-index task c634909fbcc64f46847a53657142b2d1, present 16, .git aggregate 1; fixture task 1420245c83aa42d28bf5ea171abd6abf. Local DB is outside source root; no package/install/release yet.
