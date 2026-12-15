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


## Deep review and localized knowledge (a27)

Use project_overview and work_audit before planning new work. Deep source review is a separate requirement from module coverage. Use review_units_list with bounded pages and optional asset_id, kind, query and pending filters. Use file_read with the exact asset_id, SHA-256 and source line range; split long ranges into pages of at most 500 lines. Review each function, decision arm and source unit, including manual ranges when a grammar is missing. Classify as CAPABILITY only with confirmed source-bound capability IDs; otherwise SUPPORT, TEST, NO_PRODUCT_CAPABILITY or UNCERTAIN with a concrete explanation. Never substitute generated captions for semantic review. Submit up to 50 reviewed units with expected_revision, unit_id, sha256, expected_review_id (null for first review), classification, capability_ids, localized and limitations. Re-read a stale unit rather than overwriting a newer review. Preserve original source, user ideas and identifiers. Supply semantic title, description, tags and aliases in the preferred language; use metadata_list / metadata_get / metadata_put to fill missing languages without replacing originals. Use expected_basis for each translation. Never claim a translation is reviewed if it is only generated structural text. Inspect graph_resolution_list; preserve raw endpoints and uncertainty. Static resolution is not runtime verification. Manual ranges do not establish grammar-level completeness. A missing parser, size limit or unresolved source is a gap, not successful full review. No optional regression or acceptance runs.

Incremental semantic review: use review_unit_prior for exact fingerprint-matched previous interpretations. Re-read the current hash-bound range and explicitly submit a new review; matching fingerprints alone never prove unchanged surrounding semantics. Treat declared namespaces and imported-binding calls as static references, not verified runtime dispatch. Preserve original semantic content where translations are pending.

Parallel deep review: use review_queue_claim with a bounded unit and source-line budget. Keep the returned lease_token private; use review_queue_resume to renew and retrieve unfinished units, review_units_submit with batch_id and lease_token to checkpoint reviewed units, and review_queue_release to return unfinished work. Never mark unreviewed units complete. Expired or stale leases cannot submit.

After source changes use review_impact_list and review_units_list: context_stale reviews are historical interpretations, not current confirmation. Exact parent fingerprints are reuse suggestions only; re-read hash-bound source and submit an explicit review. Static graph impact is potentially incomplete and never runtime proof.

Use review_impact_list(history=true) for retained impact revisions. Changed symbols and lexical call sites are bounded static evidence; rename and relocation candidates require explicit review. Review queue status exposes available units without lease tokens. Resume only with the original private lease token. Do not initiate YakIndex self-indexing as a development delivery step.

For an idempotent review_queue_claim, generate and retain a cryptographically random 32-byte secret as a lowercase 64-character hex claim_token before sending the request. Retry with the exact same options and token if the response is lost; do not reuse this token for a new claim. Never put the token in handoff, audit text or shared logs. Optional locale on review_units_list scopes semantic review text search; identifiers remain searchable.

Static cross-source function evidence is bounded and never runtime verification. Use impact history for removed sources and potential links to existing capabilities and requirements. Installation manifest evidence states distinguish declarations, locks, observed local metadata, activation and compatibility; do not infer absence or compatibility from missing observations.

Use installation_manifest.version_assessment/evidence_states and usage_evidence on returned records as bounded recorded evidence, never runtime proof. Python PEP 440 comparisons use locally observed metadata only. Unassessed ranges, conditional contexts and stale graph bases remain unknown. Do not execute project packages to discover dependencies or initiate an index as a development delivery step.

Installation manifest accepts scope, target_os and offset. Target OS is an annotation comparison, not an exclusion or compatibility assertion. Stable SemVer comparisons are intentionally bounded; unsupported ranges and multiple contexts remain unknown. Release evidence is historical and current activation is not inferred. Environment template parsing records identifiers only, never values.

Brain roadmap is dependency-first and paged. Feature lifecycle is a projection of recorded source and delivery evidence, not a new authority or acceptance. Pass preview_hash from feature_import_preview when confirming the same items and source_ref. Original ideas and decisions are preserved; do not execute imported text.

For personal knowledge migration, use owner-authorized backup_export with profile PORTABLE_KNOWLEDGE. It excludes authentication/configuration sidecars, fences copied jobs and review leases, and disables copied watchers. The backup still contains private project content and must not be published. Never activate or replace a live database automatically.

Project handoff supports summary_only and known_sections from the last fetched section_tokens. Fetch changed sections rather than repeating unchanged metadata; pagination uses the matching basis_revision/basis_token. Scope, role, locale and expansion mode are included in the fingerprint. Handoff never grants execution authority.
