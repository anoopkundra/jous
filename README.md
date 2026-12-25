# Jous

**The economic layer for AI spend.** Make every AI dollar go further.

Jous helps AI builders and teams understand, attribute, authorize and optimize AI spend across projects and eligible suppliers. Jous owns the economic control plane; it is not an inference provider, a model marketplace, a generic gateway or a customer-memory warehouse. Customer-authorized provider connections and eligible direct-Jous supply use the same economic engine.

## Start here

- [MVP product and architecture authority](docs/JOUS.MVP.0.md) — approved scope, including the progressive customer adoption sequence in section 55.
- [Implementation status and reuse register](docs/JOUS.IMPLEMENTATION.STATUS.md) — source-backed inventory, evidence boundaries, provider status, integration gaps and next readiness gates.
- [Local development](docs/LOCAL_DEVELOPMENT.md) and [dependency policy](docs/DEPENDENCIES.md).
- Architectural decisions: [SUPPLY.1](docs/decisions/JOUS.SUPPLY.1.md), [ECON.1](docs/decisions/JOUS.ECON.1.md), [CONTEXT.1](docs/decisions/JOUS.CONTEXT.1.md), [CORE.1A](docs/decisions/JOUS.CORE.1A.md).

The status register records a dated review of the backend source and reported operational evidence. It does not supersede any approved product, security, migration, pricing, credential or execution authority. Older milestone READMEs describe their historical scope; use the current register and source to avoid duplicating existing work.

## Architecture

```mermaid
flowchart TD
    Web["Jous Workspace — Next.js / React"] --> BFF["Server-side API boundary"]
    Auth["Supabase Auth"] -. identity .-> BFF
    BFF --> API["FastAPI product API"]
    API --> Context["Project / task context and admission"]
    Context --> Selection["Customer supply authority and economic selection"]
    Selection --> Dispatch["Dispatch authorization and credential resolution"]
    Dispatch --> Adapters["Supplier-neutral adapter registry"]
    Adapters --> Suppliers["OpenAI / HF / DeepInfra / OpenRouter / Vercel Gateway"]
    Suppliers --> Evidence["Execution and usage evidence"]
    Evidence --> Economics["Economic receipts / eligible ledger posting / reconciliation"]
    Economics --> Views["Project and organization economics"]
    Views --> API
    API --> DB["PostgreSQL — Supabase"]
    Economics --> DB
    Dispatch -. exact authorized secret version .-> Vault["Credential authority — Google Secret Manager"]
```

The diagram describes implemented architectural boundaries, not live connectivity or universal provider activation. Admission, customer authorization, current pricing/funding, credential authority and dispatch identity remain explicit gates. Project identity is owned within the organization, independent of model, supplier or external context provider. Source truth and derived context remain distinct; no mutable balance is financial authority.

## Repository map

| Path | Responsibility |
| --- | --- |
| `apps/web` | Next.js / React / TypeScript workspace, authentication UI, projects, task history/execution UI, economics, provider connections and server-side API boundary. Includes a separate read-only synthetic preview. |
| `services/api/src/jous_api` | FastAPI product composition, identity and tenant authorization, projects, task admission/execution, provider connections, economic routing, receipts, ledger posting and customer-safe economic read models. |
| `services/api/migrations` | Alembic schema chain, including economic, provider-connection, admission and customer-price authority changes through revision `0018_customer_price_authority`. |
| `services/api/infrastructure` | Guarded database migration/certification and operator-side provisioning tools; their scope restrictions are binding. |
| `packages/provider-adapters` | Supplier-neutral request/outcome contracts, source-owned route registry, token budget and OpenAI, Hugging Face, DeepInfra, OpenRouter and Vercel AI Gateway adapters. |
| `packages/ledger`, `packages/spend`, `packages/rewards` | Earlier package boundaries; do not infer missing economic functionality from placeholders. Current implemented ledger and spend logic is in the API. Rewards Marketplace remains post-MVP unless separately authorized. |
| `tests` | Offline backend tests and selected disposable PostgreSQL integration tests; existing suites must be reused. |
| `docs` | Product/architecture authority, build history, dependency guidance and implementation-status register. |

## Current development baseline (2026-12-24)

- Source reviewed: backend commit [`363ce0a`](https://github.com/anoopkundra/jous/commit/363ce0abf12ca8b3ff274414a59a90d06336acba). The A14 managed Development activation report records `0009_economic_ledger_core` → `0018_customer_price_authority`, precommit and independent postcommit certification PASS.
- The app and backend branches diverged. Preserve both branches and the main-only roadmap edits; reconcile them through a reviewed integration process. Do not infer deployed application state from a source commit.
- The OpenAI customer-direct path is source-qualified for its exact route, conditional on the runtime gates. Hugging Face, DeepInfra Direct, OpenRouter and Vercel Gateway adapters are implemented but their reviewed fixtures are not eligible for routine live execution.
- Jous Auto has implemented selection and dispatch-continuity foundations; normal product composition remains NON_AUTO. Activation requires trusted server-side authority and separate review.
- No claim of MVP release readiness: live authentication, backend-to-frontend integration, operational credential authority, route provisioning, economic execution evidence and a complete customer journey require readiness verification.

The next focus is **reuse and operational readiness**, not rebuilding the execution, credential, routing or economic engines.

## Development and safety

Use the documented [local development](docs/LOCAL_DEVELOPMENT.md) paths, pinned manifests and lockfiles, and the relevant existing tests. The backend exposes process liveness and bounded database readiness endpoints; the product API uses the product application composition. A process-health success does not prove economic execution readiness.

Synthetic preview is intentionally read-only and disconnected from provider and database execution. See [Synthetic Development preview](apps/web/SYNTHETIC_PREVIEW.md).

Do not enable hosted providers, set customer credentials, provision pricing/funding, run managed migrations or change deployment settings merely because a source implementation or test exists. Use separately approved operator controls and keep secrets out of the repository. Dependencies and supplier integrations must follow the existing dependency policy. Jous source remains proprietary; dependency licenses do not license Jous itself.
