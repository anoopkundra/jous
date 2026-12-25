# Jous implementation status and reuse register

**Review date:** 2026-12-24  
**Work order:** JOUS.DOCS.1  
**Source baseline:** [backend commit `363ce0abf12ca8b3ff274414a59a90d06336acba`](https://github.com/anoopkundra/jous/commit/363ce0abf12ca8b3ff274414a59a90d06336acba)  
**Certified source tree (reported A14):** `740e680e000dc11fb49b6a65867b154b19016801`

## 1. Purpose and authority

Read this register before starting a new work order. It records the source-backed reuse inventory and readiness gaps; it is not an execution authorization, certification artifact, commercial approval or replacement for [JOUS.MVP.0](JOUS.MVP.0.md). The current MVP adoption sequence is in section 55.7 of that specification. Where a historical README and newer implementation differ, inspect the exact source and approved scope rather than building a second implementation.

Status terms:

- **IMPLEMENTED** — source exists; do not infer operational configuration or live test results.
- **GATED** — implementation exists but a specific authority, configuration or integration condition remains.
- **REPORTED VERIFIED** — prior operational certification report states a pass; this documentation review did not repeat it.
- **PENDING** — approved work or readiness proof not established by this review.
- **POST-MVP** — outside the current release scope unless separately authorized.

The review inspected the GitHub branch deltas, selected implementation files, manifests and test inventory. It did not run tests, connect to managed databases or services, call suppliers, inspect secrets, deploy applications or establish a new certification. Earlier reported results are identified explicitly. No unobserved capability is declared operational.

## 2. Repository and environment baseline

| Ref at review | Commit | Relationship / use |
| --- | --- | --- |
| `main` | `b14ae3bbfb044f017b2bfe06a3083debc9263e6d` | Default branch; includes distinct roadmap document updates. |
| `worktree/backend-dev` | `363ce0abf12ca8b3ff274414a59a90d06336acba` | 52 ahead and 2 behind main; advanced backend, economic and migration authority. |
| `worktree/app-dev` | `44e7e8e905226fc68efc474638c1ba5bc1edaf9d` | App branch; 1 ahead and 20 behind backend at review. The unique app-side deployment changes touch Docker and Next.js configuration. |

[Backend/app comparison](https://github.com/anoopkundra/jous/compare/worktree/app-dev...worktree/backend-dev). Counts are point-in-time, not future branch invariants. Recheck refs before any integration; preserve app-only and main-only changes. Use a reviewed integration branch/PR rather than replacing a branch or advancing a certified executable baseline silently.

**Managed Development:** A13 previously remediated 60 unauthorized explicit ACL tuples and verified the 0009 baseline. The supplied A14 report records one actual successful activation transaction from `0009_economic_ledger_core` to `0018_customer_price_authority`, with precommit and independent postcommit certification, preservation of data across 15 predecessor tables, and security continuity. The pre-connection configuration rejection did not perform DDL. This is REPORTED VERIFIED for that Development operation; it does not imply production readiness, current runtime login availability, approved provider connections, route provisioning, or successful application execution. Review the existing controlled runner rather than rerunning the migration.

**Frontend:** The prior deployment observation reported a READY Vercel app deployment for the app-dev commit, with no configured backend API origin visible in the available inventory. The [synthetic preview mode](../apps/web/SYNTHETIC_PREVIEW.md) is server-controlled, read-only, and does not prove real authentication, provider or database connectivity. Current deployment, real API origin, runtime role readiness and hosting configuration require read-only verification. Marketing website and application deployment are distinct surfaces.

## 3. Reusable implementation inventory

| Area | Source / reusable entry point | Status and next proof |
| --- | --- | --- |
| Identity, organization, access and database roles | `jous_api/permissions.py`, `database.py`, `product_runtime_validation.py`; [product composition](../services/api/src/jous_api/product_app.py) | IMPLEMENTED. Validate hosted authentication/tenant isolation and separate runtime/processor connection authority; never use the migration login as runtime. |
| Projects and overview | [product_api.py](../services/api/src/jous_api/product_api.py), [organization_overview.py](../services/api/src/jous_api/organization_overview.py); [overview page](../apps/web/src/app/overview/page.tsx) | IMPLEMENTED. Create/list/read projects, customer-scoped summaries; confirm live UI/API integration. |
| Task workspace and execution | [task_api.py](../services/api/src/jous_api/task_api.py), [task_service.py](../services/api/src/jous_api/task_service.py), [execution_service.py](../services/api/src/jous_api/execution_service.py), [task-workspace.tsx](../apps/web/src/components/task-workspace.tsx) | IMPLEMENTED. Single dispatch ownership, idempotent task submission and persisted outcomes; validate a real bounded task through approved supply. |
| Context and admission | [task_context.py](../services/api/src/jous_api/task_context.py), [admission_authority.py](../services/api/src/jous_api/admission_authority.py), [openai_admission_runtime.py](../services/api/src/jous_api/openai_admission_runtime.py), `jous_supply/token_budget.py` | IMPLEMENTED for bounded task context and source-owned route-specific admission. Not a general context-envelope persistence or memory platform. Extend only under approved requirements. |
| Provider credentials and lifecycle | [provider_connections.py](../services/api/src/jous_api/provider_connections.py), [credential_authority.py](../services/api/src/jous_api/credential_authority.py), [provider_connections_api.py](../services/api/src/jous_api/provider_connections_api.py), [provider-connections.tsx](../apps/web/src/components/provider-connections.tsx) | IMPLEMENTED for OpenAI customer-owned credentials. Provider-neutral authority with Google Secret Manager implementation and fail-closed unconfigured adapter. Verify configuration/workload identity, connection lifecycle and safe version resolution. |
| Data transmission authorization | [provider_data_transmission.py](../services/api/src/jous_api/provider_data_transmission.py), [provider_connections_api.py](../services/api/src/jous_api/provider_connections_api.py) | IMPLEMENTED backend creation/list/revocation of purpose-bound OpenAI authorization. GATED in reviewed frontend: the [BFF route allowlist](../apps/web/src/lib/security.ts) and connection UI do not yet expose those authorization operations. Extend existing UI/API boundary; do not build another vault or permission engine. |
| Provider abstraction | [jous_supply registry](../packages/provider-adapters/src/jous_supply/registry.py), [supplier_dispatch.py](../services/api/src/jous_api/supplier_dispatch.py), [product_app.py](../services/api/src/jous_api/product_app.py) | IMPLEMENTED neutral route/request/outcome contracts, adapter selection and credential resolvers. Add providers through this boundary; do not rebuild generic gateway machinery. |
| Pricing and funding | [route_economics.py](../services/api/src/jous_api/route_economics.py), [economic_dispatch_authorization.py](../services/api/src/jous_api/economic_dispatch_authorization.py), [openai_route_qualification.py](../services/api/src/jous_api/openai_route_qualification.py), [route_pricing_provisioner.py](../services/api/infrastructure/route_pricing_provisioner.py) | IMPLEMENTED versioned economic inputs, funding and E1C dispatch authority. Existing pricing-provisioning operator is explicitly restricted to disposable loopback databases. GATED: approved managed provisioning/revocation and exact current commercial input evidence; do not weaken the loopback guard. |
| Usage and economic receipts | [usage_event_validation.py](../services/api/src/jous_api/usage_event_validation.py), [economic_receipts.py](../services/api/src/jous_api/economic_receipts.py), [economic_post_execution.py](../services/api/src/jous_api/economic_post_execution.py) | IMPLEMENTED normalized usage evidence and receipt derivation; recoverable post-execution processing must not redispatch. Demonstrate provenance and completeness on live bounded execution. |
| Ledger and reconciliation | [economic_ledger_posting.py](../services/api/src/jous_api/economic_ledger_posting.py), [economic_post_execution.py](../services/api/src/jous_api/economic_post_execution.py), [reconciliation migration](../services/api/migrations/versions/0010_reconciliation_evidence.py) | IMPLEMENTED immutable economic evidence and eligible Jous-borne cost journal posting, not a general wallet, payment or rewards system. Customer-direct provider expense is not Jous supplier expense. Reuse the existing processor and prove reconciliation against authorized evidence. |
| Spend intelligence and project economics | [project_economics.py](../services/api/src/jous_api/project_economics.py), [organization_overview.py](../services/api/src/jous_api/organization_overview.py), [project-economics.tsx](../apps/web/src/components/project-economics.tsx) | IMPLEMENTED customer-safe read models; distinguish computed, incomplete and unavailable evidence. Live cost visibility and full customer economic profile experience remain to be proven/extended. |
| Customer-approved supply | [customer_supply_policy.py](../services/api/src/jous_api/customer_supply_policy.py), [authorized_supply_universe.py](../services/api/src/jous_api/authorized_supply_universe.py) | IMPLEMENTED provider-neutral eligibility and exact current authority/member contracts. GATED: trusted server-side policy and authority source in operational composition. |
| Jous Auto | [server_route_selection.py](../services/api/src/jous_api/server_route_selection.py), [auto_dispatch_continuity.py](../services/api/src/jous_api/auto_dispatch_continuity.py), [execution_service.py](../services/api/src/jous_api/execution_service.py) | IMPLEMENTED deterministic selection and continuity gates. Normal product composition does not supply an AUTO selector; default is NON_AUTO. GATED: reviewed trusted authority wiring/persistence, server-controlled selection, commercial eligibility and at least two eligible alternatives for an economic-choice demonstration. Never accept a client-selected AUTO provenance marker. |
| Customer commercial price authority | [customer_commercial_price_authority.py](../services/api/src/jous_api/customer_commercial_price_authority.py), [0018 migration](../services/api/migrations/versions/0018_customer_commercial_price_authority.py) | IMPLEMENTED versioned commercial-price authority and exact dispatch binding. Managed Development schema activation REPORTED VERIFIED; approved price records and operational eligibility are separate. |
| Database migration/certification | [controlled Development runner](../services/api/infrastructure/run_development_migration.py), [migration authority](../services/api/src/jous_api/development_migration_authority.py), [transport](../services/api/src/jous_api/migration_transport.py) | IMPLEMENTED controlled migration, transaction-time prestate and precommit/independent postcommit checks. A14 completed as reported; do not repeat migration for a docs or readiness task. |

The earlier `packages/ledger`, `packages/spend` and `packages/rewards` boundaries do not imply that a separate ledger or spend service should be created. Current ledger/spend functionality is implemented inside the API. Follow the shared engine defined in MVP.0 §55.6 and §55.15.

## 4. Supplier and technology state

Supplier implementation is not synonymous with admission or actual execution. The respective source registry, exact route contract, current price, funding, permission and credential authority determine eligibility. See [adapter README](../packages/provider-adapters/README.md), [registry](../packages/provider-adapters/src/jous_supply/registry.py) and [product composition](../services/api/src/jous_api/product_app.py).

| Supplier / technology | Reuse and qualification |
| --- | --- |
| OpenAI | Existing Responses adapter, source-qualified exact customer-direct route (`openai.gpt-6-2-sol.customer-direct.v1`), input-count admission, customer connection, transmission permission, funding and pricing gates. Source declares the route eligible, not universal access to OpenAI models or verified live execution. This is the recommended first candidate subject to those gates. |
| Hugging Face | Existing HF/Qwen3-32B/DeepInfra route and adapter; `HOSTED_TOKEN_TEMPLATE_AUTHORITY_UNRESOLVED`, non-executable in normal composition. Pinned packaged tokenizer assets are provisional for hosted equivalence. |
| DeepInfra Direct | Existing Native raw-prompt adapter and exact offline route. Production serving-tokenizer identity remains externally gated. Preserve existing provider correspondence/evidence; do not repeat qualification work blindly. |
| OpenRouter | Existing adapter and credential resolver, pinned single-provider offline route, no fallback. Fixture not in production eligibility catalog. Commercial/technical authority remains gated. |
| Vercel AI Gateway | Existing adapter, credential resolver and pinned provider fixture; no approved live commercial authority for the reviewed fixture. Generation correlation ID is not a reconciled cost. Distinct from Vercel frontend hosting. |
| Supabase | PostgreSQL managed data and authentication foundation. Development schema at 0018 per A14 report; live application role/authentication gates still require verification. |
| Google Secret Manager | Existing credential authority implementation and dependency. Verify authorized configuration rather than introducing a parallel vault. |
| LiteLLM / Portkey / Vercel AI SDK | Previously evaluated commodity infrastructure. These are not direct dependencies in the reviewed [API manifest](../services/api/pyproject.toml), [adapter manifest](../packages/provider-adapters/pyproject.toml) or [web manifest](../apps/web/package.json). Reevaluate only for a documented unmet requirement and approved integration; do not replace the economic control plane. |

Anthropic/Claude and Google Gemini are approved product-direction targets in §55.9, not established live integrations in this review. Do not assume a consumer subscription confers programmatic API access.

## 5. MVP scope alignment

| Approved sequence (MVP.0 §55.7) | Current assessment |
| --- | --- |
| V1.5A-2 — Project economics | IMPLEMENTED read model and UI; live evidence PENDING. |
| BYOK.1A — Customer-authorized connection / credential lifecycle | IMPLEMENTED OpenAI foundation, GATED operational configuration and authorization UX. |
| BYOK.1B — CUSTOMER_DIRECT execution and attribution | IMPLEMENTED exact OpenAI path, GATED current authorization/funding/pricing/admission and live economic evidence. |
| AUTO.1 — Customer-approved supply / commercial eligibility | IMPLEMENTED foundations and authority contracts; GATED operational binding. |
| AUTO.2 — Deterministic Jous Auto | IMPLEMENTED engine/continuity; GATED product composition and demonstration. |
| V1.4G-2 — DeepInfra Direct | Separate external evidence gate, not a prerequisite for the BYOK/AUTO sequence. |
| Future MVP — OpenAI-compatible Jous API | PENDING after workspace economics proof. Reuse the same engine and authority; no second dispatch/accounting path. |
| Direct-Jous/freemium | Separate approved-scope workstream PENDING. No quota, free route, unlimited exposure or credit reward authority is established by the status document. |
| Rewards Marketplace, MCP execution expansion, autonomous/learning routing, outcome-based optimization | POST-MVP unless separately authorized. |

A complete customer economic profile and cost per credible completed outcome are not implied by a usage receipt or a successful individual execution. Maintain the distinction between observed/estimated/computed/reconciled evidence and future optimization authority (§54). Context is customer/project-bound; do not build a general memory platform as an MVP prerequisite.

## 6. Existing tests to reuse (not rerun for this review)

- Product/API and security: `tests/test_product_api.py`, `test_task_api.py`, `test_product_runtime_validation.py`, `test_action_authorization.py`, `test_runtime_security_foundation.py`.
- Provider and credential: `test_provider_connections.py`, `test_openai_input_count.py`, `test_openai_responses.py`, `test_supply_adapter.py`, `test_deepinfra_adapter.py`, `test_openrouter_adapter.py`, `test_vercel_gateway_adapter.py`, `test_supplier_dispatch.py`.
- Economic authority: `test_route_economics.py`, `test_economic_dispatch_authorization.py`, `test_economic_receipts.py`, `test_economic_post_execution.py`, `test_project_economics.py`, `test_organization_overview.py`, `test_customer_direct_reference_economics.py`, `test_customer_commercial_price_authority.py`.
- AUTO: `test_customer_supply_policy.py`, `test_authorized_supply_universe.py`, `test_server_route_selection.py`, `test_auto_dispatch_continuity.py`, `test_execution_service.py`, `test_task_service.py`.
- Migration/security certification: `test_development_migration_authority.py`, `test_migration_transport.py`, `test_development_bootstrap_authority.py`, related schema and reconciliation suites.
- Disposable PostgreSQL integration: `tests/integration/test_route_pricing_provisioning_postgresql.py`, `test_v1_4d_reconciliation_postgresql.py`, `test_v1_4e_1c_pre_dispatch_authority_postgresql.py`.
- Web: existing Playwright, type checking and build commands in `apps/web/package.json`; use the corresponding documented local/synthetic mode and authorized integration tests.

Previous GAP3A-C1 report at the certified backend candidate: migration authority 104/104, migration transport 10/10 and failure diagnostics 8/8 passed; bootstrap suite 13 passes and one pre-existing stale-signature error. Fresh disposable PG17.11 rehearsal and independent postcommit certification were reported successful. These are historical reported results, not a fresh test run or substitute for current CI. Preserve and identify the baseline failure rather than silently claiming all suites pass.

## 7. Readiness and implementation plan

The following is a proposed next work-order sequence, not permission to modify live infrastructure.

| Work order | Objective / acceptance evidence |
| --- | --- |
| JOUS.MVP.READINESS.1 | Read-only review: current source/branch alignment; environment and deployment inventory; authenticated backend/frontend boundary; runtime/processor role and target configuration presence; credential authority readiness; current admission, permission and pricing/funding requirements. Report exact holds, without secrets or managed changes. |
| JOUS.MVP.INTEGRATION.1 | Close only verified gaps using existing code: reviewed branch integration preserving deployment and roadmap work; connect the actual application to the approved backend; expose existing transmission permissions; certify safe credential authority; establish separately approved managed provisioning for the exact first route. Changes require scoped approval. |
| JOUS.MVP.E2E.1 | With explicit Development activation and spend authorization, demonstrate customer creates project, connects an authorized OpenAI API account, grants required transmission permissions, runs a bounded task, receives a persisted outcome, and sees usage/economic evidence in project and organization views. Verify no customer-direct supplier-cost posting to Jous. |
| Subsequent supply/AUTO work | Qualify at least one additional approved route (DeepInfra external evidence track may run independently); wire existing server-side AUTO authority; demonstrate deterministic choice and revalidation, including denied paths. Do not rebuild the selector or dispatch engine. |
| Further MVP work | Direct-Jous freemium and compatible API as independently scoped, shared-engine workstreams. No expansion beyond approved scope. |

**Definition of readiness:** source implementation and schema activation are necessary but insufficient. A verified customer journey must use real authorized identity, operational runtime/processor access, exact current permissions and pricing/funding, bounded provider execution, trustworthy persisted evidence and customer-safe economic views. Until those gates pass, report the actual integration or authority hold rather than a numerical completion percentage.

## 8. Reuse rule for future work orders

Before proposing new code, locate the applicable source modules and tests above, inspect the current branch and build-journey/decision records, identify the exact missing behavior or authority, and define the smallest change. Prefer composition, reuse and extension over parallel implementations.

In particular: do not recreate provider adapters, the execution and token-admission engine, credential lifecycle/authority, ledger/receipt processor, scoped economic read models, customer eligibility/universe, or economic route selector merely because a historical README omits them. Do not use this register as authority to deploy, migrate, provision prices or credentials, enable supplier calls or change approved MVP scope. Update the register with source commit, evidence type and status after reviewed milestones.
