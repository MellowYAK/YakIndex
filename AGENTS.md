# YakIndex development rules

Rule 1 - No hard-coded user-facing text. All labels, buttons, headings, placeholders, tooltips, notifications, validation/error messages and accessibility text must use the project's centralized localization (i18n) resources, including the default language. Use stable keys and UTF-8; preserve interpolation and RTL. Keep protocol identifiers, technical data and nonlinguistic icons separate. Never substitute question marks for missing translations or silently fall back to a damaged string. Validate dictionary key parity, encoding, and rendered UI in every supported language before release. Apply this rule to web, desktop, tray and any new interface. For projects without an i18n system, introduce a suitable centralized resource for new or changed UI text; do not rewrite unrelated code without authorization.

Implement the standalone YakIndex product in the ordered stages of the owner-supplied YakIndex_DEVELOPMENT_HANDOFF_HE.md (1.0, 2026-12-12). Read that document and AI_EXECUTION_PROTOCOL_HE.md 2.2, AI_PROJECT_HYGIENE_PROTOCOL_HE.md 2.1, MELLOWCODEX_HANDOFF_PROTOCOL_HE.md 3.1, and VERSION_CONTINUITY_PROTOCOL_HE.md 1.0 before development. The original supplied package remains the roadmap; do not publish it without reviewing private contents.

Read VER/VERSIONINFO.md and VER/<stage>/VERSIONINFO.md before changing code; create the stage record first and append checkpoints and evidence as work proceeds. Continue the first incomplete condition without repeating valid tests. Separate source, built, published, installed, runtime and customer acceptance. Use one inventory and canonical SQLite database outside the source root; one graph engine after its gate; no internal AI agent. Record exclusions, hashes, provenance, unknowns and lifecycle. A proposed semantic mapping is not runtime verification.

Only change this repository. APC and MellowCodex are read-only references. Do not copy proprietary/unlicensed source. Use MellowCodex as a normal MCP tool only, with review; no SelfDevelop, Guard, OwnerBroker, Qt or agent loop in YakIndex. Never bypass permissions or force push. Explicit Git staging, no private data in publication. English default UI with i18n keys, Hebrew RTL and Russian dictionaries.

Before each task read the applicable stage and source/license decisions. Validate each slice, remove replaced code within scope, refresh YakIndex's own map, and update VER before dependent stages. Keep the user's original final acceptance criteria unchanged.

Use integration/AGENT_INSTRUCTIONS.md for the universal YakIndex workflow, including for this repository.


Use work_prepare for local-heavy processing and work_audit before handoff. The developer/local model supplies semantic names, descriptions, tags and functional links; if missing, an authorized external brain resumes only the outstanding semantic work. Never repeat unchanged work or claim coverage without evidence.

Durable indexing: defer=true submits local technical work, not a completed task. An active API or authorized MCP host drains the queue; use job_status with the original root ID, or job_list after reconnect. Inspect work_audit after technical completion; review/semantic gaps persist independently of the client. UNCONFIRMED requires investigation, not automatic replay. Never equate technical COMPLETE with total project completion.

## Development delivery policy

Implement, build, install, deploy and deliver. Optional acceptance, browser acceptance, regression suites and dry runs are manual and performed only when explicitly requested. Customer acceptance is separate from deployment. Mandatory build, security and safe migration requirements remain in place. Never report unrun checks as passed. All UI captions use translation keys.

Use the a24 persistent workflow and evidence provenance described in integration/AGENT_INSTRUCTIONS.md. Finalization is source-scoped; acceptance belongs to the customer.
