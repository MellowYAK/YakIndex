# Stage 4 - Capability lifecycle ledger
Status: DONE
Base: 5046373e9df50320c58fae59acd44512efe69807
Scope: YI-09. Immutable version lineage, source/build/environment identity, evidence, defects and repairs, separate implementation/verification/activation/deployment/acceptance, stale/regression.
Acceptance: actual local fixture v1 pass, v2 stale and actual fail/regression, v3 repair/pass; original version/evidence retained. External evidence claims never automatically VERIFIED. Self capability registration.
NEXT: Stage 5, full local React GUI and actual screen/control acceptance.
PASS: actual 3-version fixture v1 output 2 PASS, v2 output 3 regression, v3 output 2 PASS, repair linked and history persisted (e21c4b65a5c341efb74887b02946f2b8). External claim UNVERIFIED; customer NOT_ACCEPTED. Each artifact hash and actual timestamps stored.
PASS: self Static Graphify mapping capability version 0.1, actual graph acceptance evidence artifact SHA256 cafebc7af59fc5407b17be8d78e3e9019f2b08af948079b3dddd57be5baedfdd (22a345b9c5dd4ac0b82eff75fa5038ff), fresh MCP readback. Local trusted integration only; external claims cannot mark VERIFIED. State axes independent; acceptance not recorded by development.