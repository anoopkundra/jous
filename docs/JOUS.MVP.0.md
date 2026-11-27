\# JOUS.MVP.0 — Product Requirements \& Architecture



\*\*Status:\*\* APPROVED IMPLEMENTATION CONTRACT  

\*\*Version:\*\* 2.0  

\*\*Project:\*\* Jous  

\*\*Canonical Domain:\*\* jous.si  

\*\*Depends on:\*\* JOUS.SUPPLY.1, JOUS.ECON.1, JOUS.CONTEXT.1  

\*\*Implementation Owner:\*\* Jous  

\*\*Primary Engineering Agent:\*\* Codex  

\*\*Updated:\*\* October 4, 2026



\---



\# 1. Purpose



JOUS.MVP.0 defines the canonical product, economic, technical and implementation boundary for the first Jous MVP.



This specification supersedes the earlier pre-implementation JOUS.MVP.0 planning specification where the two conflict.



Detailed supplier decisions remain authoritative in:



\- `docs/decisions/JOUS.SUPPLY.1.md`



Detailed wallet, funding, unit economics and rewards decisions remain authoritative in:



\- `docs/decisions/JOUS.ECON.1.md`


Detailed project context, memory and customer execution-policy decisions remain authoritative in:


\- `docs/decisions/JOUS.CONTEXT.1.md`



This document converts those decisions into an implementation contract.



The objective is to prevent implementation drift while allowing engineering flexibility inside explicitly defined boundaries.



\---



\# 2. Product Thesis



Jous is the economic layer between AI builders and the AI ecosystem.



Jous is not primarily:



\- another chatbot,

\- another generic LLM gateway,

\- another model marketplace,

\- another vibe-coding IDE,

\- or another AI subscription bundle.



Jous exists to help people who build with AI understand, optimize and recover value from their AI spending.



Primary customer promise:



> Make every AI dollar go further.



Primary economic question:



> How should your next AI dollar be spent?



Rewards proposition:



> Earn Jous Rewards on eligible AI spending and unlock value across the tools you use to build with AI.



Spend Intelligence proposition:



> See what it really costs to build with AI.



Community idea:



> keep building.



\---



\# 3. Product Flywheel



The customer loop is:



\*\*SEE → OPTIMIZE → EARN → REDEEM → BUILD MORE → REPEAT\*\*



The long-term business flywheel is:



\*\*More Builders  

→ More AI Spending  

→ More Aggregated Demand  

→ Better Supplier Economics  

→ Lower Effective Acquisition Cost  

→ Better Customer Savings and Rewards  

→ Greater Retention  

→ More Builders\*\*



The long-term moat is not gateway technology.



The moat is the combination of:



\- customer financial relationships,

\- aggregated AI demand,

\- supplier economics,

\- usage intelligence,

\- project economics,

\- rewards,

\- customer economic profiles,

\- effective-cost optimization,

\- and eventually a broader authorized value network.



Canonical principle:



> The gateway is not the moat. The economic relationship with the AI builder is the moat.



\---



\# 4. Initial Customer



Jous should initially serve people who have crossed from merely using AI to building with AI.



\## Initial Segments



| Segment | Monthly AI / Build Spend | MVP Priority |

|---|---:|---|

| AI Explorer | Under $50 | Not initial target |

| AI User | $50–$199 | Future |

| AI Builder | $200–$499 | Core |

| AI Power Builder | $500–$1,999 | Highest |

| AI Studio / Team | $2,000–$9,999 | Expansion |

| AI Business | $10,000+ | Later B2B / enterprise |



The MVP should optimize primarily for:



\- founders,

\- developers,

\- vibe coders,

\- indie hackers,

\- creators,

\- consultants,

\- agencies,

\- technical operators,

\- and small AI-building teams.



\## Beta Cohort



Target approximately 50 qualified builders.



Suggested initial distribution:



\- 20 spending approximately $200–$500/month,

\- 20 spending approximately $500–$2,000/month,

\- 10 spending $2,000+/month.



The purpose of the beta is not simply account growth.



It is to prove that serious builders will move meaningful economic activity through Jous.



\---



\# 5. Customer Problem



AI-building spend is fragmented across:



\- AI subscriptions,

\- model APIs,

\- coding tools,

\- media generation,

\- hosting,

\- databases,

\- domains,

\- observability,

\- communication infrastructure,

\- and developer tools.



Builders often cannot answer:



> What did it actually cost me to build this project?



Common problems include:



\- no unified AI/build spend view,

\- unclear effective cost,

\- fragmented credits and balances,

\- weak project-level attribution,

\- overlapping subscriptions,

\- poor visibility into model/provider economics,

\- and little economic value returned after spending.



Jous should progressively turn fragmented AI spending into an understandable economic system.



\---



\# 6. MVP Success Condition



JOUS.MVP.0 is a closed-loop economic proof.



A qualified builder should be able to:



1\. create a Jous account,

2\. create or select a project,

3\. use eligible free AI or fund Jous Balance,

4\. choose Jous Auto, an allowed model stack, or a pinned logical model according to available execution-policy controls,

5\. submit a request,

6\. receive a streaming response,

7\. have usage captured,

8\. see the actual or reconciled economic cost,

9\. have the correct balance deducted when applicable,

10\. receive an eligible reward,

11\. see project-level spend,

12\. understand measurable savings where defensible,

13\. and review economic history.



Every material financial event must be reconstructable.



The MVP succeeds when serious AI builders move meaningful activity through Jous because the combination of:



\- Spend Intelligence,

\- Project Economics,

\- effective cost,

\- AI access,

\- and rewards



is materially better than their fragmented alternative.



\---



\# 7. Jous Usage Modes



Jous ultimately supports three modes.



\## USE



Consume AI directly through Jous Workspace.



\*\*MVP:\*\* YES.



The Workspace should provide a focused multi-model experience without attempting to recreate a full development environment.



\## CONNECT



Connect external AI/build services to Jous Spend Intelligence.



\*\*MVP:\*\* LIMITED.



Support only integrations necessary to validate Spend Intelligence, BYOK and economic attribution.



Do not build a broad connector catalog.



\## BUILD



Use the Jous API/SDK from applications and agents.



\*\*MVP:\*\* YES, after the Workspace economic path is proven.



Provide a narrow OpenAI-compatible API using the same:



\- model registry,

\- supply adapters,

\- UsageEvents,

\- ledger,

\- project attribution,

\- pricing,

\- rewards,

\- and reconciliation path.



No mode may create a parallel economic system.



\---



\# 8. Product Architecture Principle



Jous should not rebuild mature commodity AI infrastructure when commercially permissive open-source components already exist.



Engineering effort should concentrate on Jous's differentiated IP:



\- Jous Ledger,

\- Jous Balance,

\- Spend Intelligence,

\- Project Economics,

\- Rewards Engine,

\- Customer Economic Profile,

\- Effective-Cost Engine,

\- Economic Routing,

\- supplier economics,

\- and future Rewards Marketplace economics.



Commodity infrastructure should remain replaceable.

## JOUS.OSS.1 — Commodity Infrastructure Reuse & Build-vs-Adopt Policy

Canonical engineering rule:

> **Don't rebuild commodity infrastructure. Build Jous IP.**

For every new capability, engineering must ask:

1. Is this differentiated Jous IP?
2. If not, does a mature OSS or managed solution already solve it?
3. Can it be adopted without compromising Jous's domain boundaries, economics, security, portability, or customer-data boundaries?
4. If yes, prefer **ADOPT** or **INTEGRATE** over **BUILD**.

This rule does not authorize dependency adoption. A candidate is evaluated only when its corresponding MVP phase requires the capability. Do not refactor working code merely to adopt a third-party component, and do not add a dependency simply because it appears in the candidate matrix.

Existing approved Jous domain boundaries remain authoritative. Commodity infrastructure must remain replaceable behind Jous-owned boundaries, and Jous domain/business logic must not migrate into third-party products. Before adoption, every dependency requires license, security, maintenance, lock-in, and data-boundary review.

Jous must build and own its differentiated economic control plane, including the Jous Ledger, Spend Intelligence, Project Economics, Effective-Cost Engine, Economic Routing, Customer Economic Profile, Rewards Engine, economic decisions and receipts, supplier economics, completion/outcome economics, and Jous-specific policy/economic semantics.

### Component-selection matrix

EVALUATE means candidate only; it is not approval to install, integrate, configure, or refactor around the component. An existing authoritative Jous decision may establish a different status.

| Capability | Classification | Candidate | Jous-owned boundary | MVP timing | Evaluation status | Decision | Rationale |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Authentication/session management | INTEGRATE | Supabase Auth | Jous identity adapter; organization/workspace/project membership and domain authorization | Identity/auth phase | APPROVED BY EXISTING CORE.1A DECISION | Use behind replaceable auth boundary | Existing CORE.1A decision approves Supabase Auth while keeping Jous authorization authoritative |
| PostgreSQL/database | ADOPT | Existing Supabase/Postgres | Jous schemas, migrations, domain model, ledger/economic semantics | Foundation | APPROVED / EXISTING | Continue existing managed PostgreSQL | Existing architecture already uses PostgreSQL while avoiding unnecessary Supabase-specific domain semantics |
| Tenant data enforcement | ADOPT / INTEGRATE | Postgres/Supabase RLS | Jous authorization policy and tenant/domain authority | Security/RLS phase | APPROVED IN EXISTING CORE.1A ARCHITECTURE | Use as defense in depth | RLS enforces data isolation; it does not replace Jous product authorization |
| UI primitives | ADOPT | shadcn/ui | Jous design system and product behavior | Workspace/UI phase | EVALUATE | Undecided | Avoid rebuilding commodity primitives without outsourcing Jous UX |
| Chat Workspace patterns | ADOPT selectively | shadcn chatbot/template patterns | Jous Workspace behavior, Project Context UX, Jous Auto UX and economic explanations | Workspace/UI phase | EVALUATE | Undecided | Reuse commodity chat/message/composer patterns without outsourcing the Jous product experience |
| Streaming AI interaction | ADOPT | Vercel AI SDK | Jous execution policy, context, economic decision and Workspace semantics | Workspace/UI phase | EVALUATE / EXISTING MVP CANDIDATE | Evaluate at USE.1 | Reuse streaming/provider interaction plumbing while keeping Jous Workspace proprietary |
| Tables | ADOPT | TanStack Table | Jous Spend Intelligence/Project Economics semantics and interactions | Spend UI phase | EVALUATE | Undecided | Commodity table behavior can remain below Jous-owned economic experience |
| Charts | ADOPT | Recharts | Jous visual language, metrics, explanations, economic semantics | Spend UI phase | EVALUATE | Undecided | Chart rendering is commodity; Jous owns what is measured and explained |
| Application/object storage | INTEGRATE | Supabase Storage initially; Cloudflare R2 where appropriate | Jous object metadata, authorization, retention/data policy | File/context phase | EVALUATE | Undecided | Keep storage provider replaceable and data boundaries explicit |
| Bot protection | INTEGRATE | Cloudflare Turnstile | Jous access/onboarding policy | Public exposure phase | EVALUATE | Undecided | Commodity abuse control should not become domain authority |
| Error/performance monitoring | INTEGRATE | Sentry | Jous telemetry policy and sensitive-data boundaries | Operational hardening | EVALUATE | Undecided | Prefer mature observability while controlling data exposure |
| Product analytics/feature flags | INTEGRATE | PostHog | Jous event semantics, consent/data policy, rollout authority | Beta/product analytics phase | EVALUATE | Undecided | Avoid custom analytics/flag infrastructure unless justified |
| Durable/background workflows | ADOPT / INTEGRATE | Inngest | Jous workflow commands, idempotency/economic semantics | Async workflow phase | EVALUATE | Undecided | Evaluate mature orchestration when durable background work is required |
| Commodity usage metering | ADOPT / INTEGRATE | OpenMeter / Kong | Jous Ledger, attribution, provider/effective cost, charges, savings, rewards, completion economics, reconciliation | Usage/economics phase | EVALUATE | Undecided | External metering may count usage but cannot become the canonical economic ledger |
| Payments/payment collection | INTEGRATE | Stripe | Jous charges, rewards, ledger and economic calculations | Funding phase | EVALUATE | Undecided pending gate review | Processor handles payment rails; Jous remains economic authority |
| AI gateway/provider plumbing | ADOPT / INTEGRATE | Portkey / LiteLLM; approved supply-adapter strategy | Jous Model Registry, SupplyAdapter, economic routing and supplier economics | Supply/execution phase | EVALUATE | Continue existing evaluation | Gateway plumbing is commodity and must remain below Jous-owned routing/economic boundaries |
| Transactional email | INTEGRATE | Established provider | Jous notification policy, templates and domain events | Onboarding/notification phase | EVALUATE | Undecided | Evaluate a maintained provider rather than custom mail infrastructure |

### Explicit authority boundaries

**Supabase Auth.** Supabase Auth may establish user identity, credentials, sessions, and authentication lifecycle. Jous remains authoritative for organization/workspace/project membership, economic authority, budgets, agent permissions, model/provider policy, and other Jous domain authorization.

**Metering.** A commodity metering system may count usage. It must not become the canonical Jous economic ledger. Jous owns attribution, provider cost, effective cost, customer charge, savings, rewards, retries/completion economics, and reconciliation semantics.

**UI.** shadcn/ui, shadcn chatbot/template patterns, Vercel AI SDK, TanStack Table, and Recharts may supply commodity UI, chat, streaming, and visual primitives. Jous owns its design system, Project Economics experience, Spend Intelligence visualizations, Jous Auto UX, economic explanations, and other differentiated product behavior.

### Dependency-record rule

docs/DEPENDENCIES.md records dependencies actually introduced into the implementation. Speculative candidates in this matrix must not be added there. When a candidate reaches its MVP phase, perform a lightweight evaluation before adoption and record the decision and required license/security/maintenance/lock-in/data-boundary evidence.




\---



\# 9. Classification Model



Every major capability should be classified as:



\## BUILD



Jous creates and owns it as differentiated product or authoritative control plane.



\## ADOPT



Jous uses commercially permissive open-source infrastructure.



Components must be:



\- pinned,

\- reviewed,

\- documented,

\- isolated,

\- and replaceable.



\## INTEGRATE



Jous connects to an external provider or service through a replaceable adapter.



\## DEFER



Capability is intentionally excluded from MVP.



Do not create unnecessary scaffolding for deferred capabilities.



\---



\# 10. MVP Architecture Layers



\## Layer 1 — Jous Customer Experience



Includes:



\- Jous Workspace,

\- Spend Dashboard,

\- Projects,

\- Wallet,

\- Rewards,

\- Offers,

\- funding,

\- account,

\- usage history.



\*\*Ownership:\*\* BUILD.



\## Layer 2 — Jous Economic Control Plane



Includes:



\- Ledger,

\- Wallet,

\- Spend Intelligence,

\- Project Economics,

\- Customer Economic Profile,

\- Rewards Engine,

\- pricing,

\- JEAC,

\- economic policy,

\- reconciliation,

\- supplier inventory.



\*\*Ownership:\*\* BUILD.



\## Layer 3 — Jous Supply Control



Includes:



\- Jous Model Registry,

\- SupplyAdapter interface,

\- SupplyQuote,

\- RouteDecision,

\- UsageEvent normalization,

\- commercial eligibility,

\- fallback policy.



\*\*Ownership:\*\* BUILD.



\## Layer 4 — Commodity AI Infrastructure



Includes:



\- gateway plumbing,

\- streaming SDKs,

\- retries,

\- provider abstraction,

\- observability,

\- metering infrastructure.



\*\*Ownership:\*\* ADOPT where appropriate.



\## Layer 5 — AI Suppliers



Includes:



\- Hugging Face,

\- Vercel AI Gateway,

\- OpenRouter,

\- BYOK,

\- and future direct suppliers.



\*\*Ownership:\*\* INTEGRATE.



\---



\# 11. Supplier-Neutral Rule



Hard architectural principle:



> NO AI SUPPLIER DEPENDENCY ABOVE THE ADAPTER BOUNDARY.



Jous domain objects must not depend directly on supplier-specific model IDs or supplier response schemas.



Conceptual flow:



\*\*Customer / Workspace  

→ api.jous.si  

→ Jous Control Plane  

→ Jous Economic Router  

→ Gateway / Supply Adapters  

→ AI Suppliers\*\*



Jous owns the economic decision.



Suppliers execute inference.



Gateways provide plumbing.



\---



\# 12. Canonical Supply Routes



JOUS.SUPPLY.1 establishes the initial supply architecture.



The MVP must support replaceable adapters for:



\### Hugging Face



Primary current candidate for economically efficient open-model supply.



Benchmark observations included:



\- successful authentication,

\- OpenAI-compatible execution,

\- DeepSeek V3.2,

\- automatic provider selection,

\- forced DeepInfra,

\- forced Featherless,

\- supplier switching without changing logical model,

\- token usage capture,

\- and no observed HF funding/platform surcharge on the tested credit purchase.



\### Vercel AI Gateway



Strong managed routing/resilience supply route.



Validated capabilities included:



\- provider forcing,

\- provider sorting,

\- fallback,

\- TTFT sorting,

\- token accounting,

\- cost accounting.



Jous must not assume Vercel's default routing is economically optimal for Jous.



\### OpenRouter



Strong broad supplier marketplace and market-intelligence route.



Useful for:



\- supplier breadth,

\- provider telemetry,

\- pricing comparison,

\- model availability,

\- fallback options.



Funding overhead must be included in JEAC.



\### BYOK



BYOK is a first-class Jous route.



Customers may supply eligible provider credentials while Jous provides:



\- Workspace,

\- project attribution,

\- Spend Intelligence,

\- usage normalization,

\- and economic context.



\---



\# 13. Supply Adapter Contract



Each supply adapter should conceptually support:



\- `quote()`

\- `execute()`

\- `get\_usage()`

\- `get\_balance()`

\- `health()`

\- `capabilities()`



Initial adapter implementations:



\- `HuggingFaceSupplyAdapter`

\- `VercelSupplyAdapter`

\- `OpenRouterSupplyAdapter`

\- `BYOKSupplyAdapter`



Future suppliers must enter through the same boundary.



\---



\# 14. Jous Model Registry



Jous must maintain an internal model registry.



Customer-facing and internal logical model identities must not depend on a single supplier.



A logical model may map to multiple execution routes.



The registry should support concepts including:



\- Jous model ID,

\- display name,

\- model family,

\- capabilities,

\- context limit,

\- input modalities,

\- output modalities,

\- supplier routes,

\- provider-specific IDs,

\- availability,

\- pricing evidence,

\- free eligibility,

\- commercial eligibility,

\- quality metadata,

\- and operational status.



For JOUS.FREE.1 also support:



\- `free\_eligible`

\- `free\_source`

\- `free\_cost\_to\_jous`

\- `free\_daily\_limit`

\- `free\_monthly\_limit`



Commercial status should support:



\- UNREVIEWED

\- SELF\_SERVICE\_APPROVED

\- BYOK\_ONLY

\- NEGOTIATED

\- RESTRICTED

\- DISABLED



Technical availability never overrides commercial status.



\---



\# 15. JOUS.CORE.1 — Foundation



JOUS.CORE.1 establishes the authoritative Jous domain.



Core entities should include:



\- User,

\- Organization,

\- OrganizationMembership,

\- Project,

\- Wallet,

\- LedgerAccount,

\- LedgerEntry,

\- Transaction,

\- Provider,

\- ProviderCredential,

\- Model,

\- ModelRoute,

\- UsageEvent,

\- PriceQuote,

\- RouteDecision,

\- Reward,

\- RewardRule,

\- Promotion,

\- SupplyInventory,

\- Settlement,

\- Offer,

\- Redemption.



PostgreSQL is the durable financial and operational system of record.



Supabase may provide managed PostgreSQL infrastructure, but Jous domain logic must not depend unnecessarily on Supabase-specific semantics.



\---



\# 16. Jous Ledger



The Jous Ledger is differentiated Jous IP.



It must use:



> append-only double-entry accounting.



Every financial movement must be reconstructable.



Never use a mutable:



`user.balance`



as the financial source of truth.



Balance is derived from ledger state.



Ledger architecture must support:



\- customer funding,

\- Jous Balance,

\- usage charges,

\- refunds,

\- adjustments,

\- Jous Rewards,

\- reward reversals,

\- promotional subsidies,

\- supplier economics,

\- and reconciliation adjustments.



History must never be silently rewritten.



Corrections require compensating entries.



\---



\# 17. Jous Balance



Jous Balance represents customer-purchased prepaid value usable for eligible Jous services.



For MVP it is:



\- not a bank account,

\- not peer-to-peer money,

\- not freely transferable,

\- not customer-withdrawable cash,

\- and not an investment.



Purchased Jous Balance must remain distinct from Jous Rewards.



\---



\# 18. Jous Rewards



Jous Rewards represent promotional or economically funded value.



MVP rewards are:



\- non-cash,

\- non-withdrawable,

\- non-transferable,

\- rule-based,

\- capped where appropriate,

\- and usable only for eligible Jous services/offers.



Reward states should support:



\- PENDING

\- SETTLED

\- AVAILABLE

\- REDEEMED

\- EXPIRED

\- REVERSED



Reward events must be ledger-backed and auditable.



\---



\# 19. Rewards Economic Principle



Do not hard-code:



`reward\_rate = 2%`



or any permanent universal percentage.



Canonical principle:



> Rewards must be funded by measurable economic capacity, not by a permanently fixed percentage of gross AI spend.



Economic capacity may come from:



\- supplier savings,

\- routing efficiency,

\- model optimization,

\- negotiated discounts,

\- rebates,

\- payment-method savings,

\- partner funding,

\- or deliberate promotional/CAC budgets.



\---



\# 20. Reward Types



The MVP architecture should distinguish:



\## Usage Rewards



Generated from eligible AI usage where economics permit.



\## Funding Bonus



Generated from economically favorable funding behavior.



\## Promotional Rewards



Explicitly funded by Jous as CAC or retention expense.



\## Partner-Funded Rewards



Future rewards funded by providers or ecosystem partners.



Every reward must record its funding source.



\---



\# 21. JOUS.PAY.1 — Funding



Initial funding rail:



\*\*Stripe or another approved processor after final commercial/legal validation.\*\*



Support:



\- card,

\- ACH/bank where approved,

\- funding intent,

\- authorization,

\- settlement,

\- failure,

\- refund,

\- dispute,

\- fee,

\- reconciliation.



Cards remain fully supported.



ACH should be positioned as:



> Bank Account — Best Value



when lower funding cost justifies an additional Funding Bonus.



Funding costs must be configurable.



Do not hard-code processor rates.



\---



\# 22. Customer and Supplier Money Separation



Customer funding and supplier funding are separate systems.



Do not implement:



\*\*Customer deposits $100 → immediately buy $100 supplier credits.\*\*



Instead:



\*\*Customer Funding → Jous Balance\*\*



and separately:



\*\*Jous Treasury → Supplier Inventory\*\*



Supplier replenishment should consider:



\- demand,

\- JEAC,

\- supplier reliability,

\- expiration,

\- concentration,

\- working capital,

\- and funding overhead.



\---



\# 23. Supplier Inventory



Jous must maintain supplier inventory independently from customer wallets.



Conceptual fields:



\- supplier,

\- account,

\- available\_credit,

\- reserved\_credit,

\- estimated\_days\_remaining,

\- replenishment\_threshold,

\- replenishment\_target,

\- funding\_cost,

\- expiration\_date,

\- last\_reconciled\_at,

\- status.



Supplier inventory must reflect the actual economic instrument.



Example:



Hugging Face account credits must not automatically be represented as DeepInfra inventory merely because DeepInfra executes a request.



\---



\# 24. JEAC



Canonical metric:



\# Jous Effective Acquisition Cost



Conceptually:



\*\*JEAC =\*\*



provider inference cost  

\+ gateway/platform cost  

\+ supplier funding overhead  

\+ attributable payment/funding overhead  

\+ directly attributable operational cost  

\+ retry/failure economic adjustment  

− supplier discounts  

− rebates  

− supplier-funded incentives



Long-term optimization should increasingly focus on:



> JEAC per successful task



rather than merely token price.



\---



\# 25. Customer-First Economic Optimization



Jous must never optimize solely for Jous margin.



Economic decisions should consider:



\- customer effective cost,

\- model capability,

\- expected quality,

\- reliability,

\- latency,

\- context requirements,

\- commercial eligibility,

\- customer constraints,

\- and sustainable Jous economics.



Canonical principle:



> Jous optimizes customer value, not merely Jous margin.



\---



\# 26. Jous Auto



Jous Auto is a Jous product capability.



It must not simply expose another gateway's automatic routing as though that were proprietary Jous intelligence.



Conceptually:



\*\*Task Understanding  

→ Project / Customer Execution Policy  

→ Context Requirement  

→ Context Retrieval  

→ Context Assembly  

→ Context Optimization  

→ Capability Requirements  

→ Eligible Model(s)  

→ Customer Model Preference  

→ Eligible Supplier Routes  

→ Economic Evaluation  

→ Execution  

→ Usage Measurement  

→ Outcome Measurement  

→ Reward Calculation\*\*



For the earliest MVP stage, Jous may use simple deterministic policy and underlying infrastructure capabilities while collecting proprietary economic evidence.



Complex autonomous routing should not be built before enough evidence exists.



\---



\# 27. Execution Policy and Routing Modes


JOUS.CONTEXT.1 establishes three canonical customer execution-policy modes:


\### JOUS_AUTO


Jous selects the logical model and eligible supplier route within customer constraints.


\### MODEL_STACK


The customer defines an ordered logical-model preference stack. Jous must respect that order and may optimize eligible supplier selection underneath each logical model.


\### PINNED_MODEL


The customer pins one logical model. Jous may optimize eligible supplier selection underneath that model. Cross-model fallback is allowed only when customer policy explicitly permits it.


Canonical principle:


> Customer policy constrains optimization. Jous optimizes within those constraints.


Model selection and supplier selection are separate architectural decisions.


Context continuity must survive transitions among JOUS_AUTO, MODEL_STACK and PINNED_MODEL.


Within JOUS_AUTO and other permitted execution policies, architecture should allow routing preferences such as:



Architecture should allow future modes such as:



\### Jous Economy



Optimize expected JEAC subject to capability and reliability constraints.



\### Jous Fast



Prioritize TTFT and completion latency subject to economic guardrails.



\### Jous Balanced



Balance:



\- cost,

\- reliability,

\- latency,

\- and capability.



This is the preferred conceptual general-purpose policy.



\### Jous Auto



Uses task and customer context to select the appropriate model, route and economic policy.



Not all modes need to be exposed in the first UI.



\---



\# 28. Economic-Aware Fallback



Fallback must be treated as an economic event.



Future controls should support:



\- `max\_fallback\_cost\_multiplier`

\- `max\_absolute\_task\_cost`

\- `minimum\_provider\_health`

\- `maximum\_latency`

\- capability requirements.



A cheap failed route followed by an expensive fallback may produce a successful task with poor economics.



All upstream attempts must therefore be observable to JEAC.



A retry chain must never create duplicate customer deductions.



\---



\# 29. JOUS.FREE.1 — Free Inference Acquisition Layer



Freemium is part of MVP.



Jous Free is not intended to become an unlimited free chatbot.



Its purpose is:



> Acquire qualified AI builders and bring them into the Jous economic network.



Three supply classes may support Free.



\## Supplier-Funded / Zero-Cost Supply



Preferred.



Use commercially eligible free or zero-cost capacity where sustainable.



\## Jous Promotional Supply



Jous may deliberately subsidize limited premium inference.



This must be recorded as CAC/promotional expense.



\## BYOK



Customer supplies provider economics while Jous supplies economic intelligence and workflow.



\---



\# 30. Free Eligibility



Free execution routes require:



`free\_eligible = TRUE`



and:



`commercial\_eligible = TRUE`



Supplier free tiers and promotions must never be assumed permanent.



Limits must be configurable.



Support:



\- daily limits,

\- monthly limits,

\- abuse controls,

\- route availability,

\- supplier availability.



\---



\# 31. Free Usage Accounting



Free does not mean economically invisible.



Every free request must still create a UsageEvent.



Record:



\- user,

\- organization,

\- project,

\- logical model,

\- supplier,

\- route,

\- units/tokens,

\- supplier cost,

\- JEAC where applicable,

\- customer charge,

\- subsidy,

\- timestamp,

\- commercial status.



A customer charge of $0 does not imply Jous cost of $0.



\---



\# 32. Product Ladder



\## Jous Free — $0



Initial capabilities:



\- curated free/zero-cost AI capacity,

\- basic Jous Auto,

\- basic Spend Intelligence,

\- basic project attribution,

\- no payment method required merely to use eligible free capacity.



\## Jous Builder — Pay For What You Use



Capabilities:



\- premium models,

\- funded Jous Balance,

\- fuller economic routing,

\- Project Economics,

\- Jous Rewards,

\- Funding Bonuses,

\- richer Spend Intelligence.



Do not introduce a conventional fixed-price Jous Pro subscription until recurring premium value has been demonstrated.



\---



\# 33. JOUS.USE.1 — Jous Workspace



Jous Workspace is a focused multi-model interface.



MVP should support:



\- text/chat,

\- execution-policy selection,

\- Jous Auto,

\- model-stack controls where entitled,

\- pinned-model controls where entitled,

\- project context continuity,

\- streaming,

\- projects,

\- usage cost,

\- Jous Balance,

\- rewards visibility,

\- basic conversation history.



The Workspace exists to prove the Jous economic loop.



It must not attempt to recreate:



\- Cursor,

\- Emergent,

\- Replit,

\- Runway,

\- full agent IDEs,

\- image studios,

\- video studios,

\- voice studios.



Use Vercel AI SDK or equivalent approved permissive infrastructure for streaming/provider interface plumbing where appropriate.



Jous owns the economic experience around it.



\---



\# 34. JOUS.SPEND.1 — Spend Intelligence



Spend Intelligence is differentiated Jous IP.



MVP should support:



\- onboarding spend profile,

\- normalized AI spending,

\- categories,

\- projects,

\- monthly views,

\- annualized views,

\- supplier/model attribution,

\- Jous-routed spend,

\- basic manual/imported external spend where practical.



Jous must distinguish:



\- actual settled cost,

\- estimated cost,

\- reference price,

\- savings estimate,

\- and promotional value.



Never present an estimate as settled financial fact.



Savings claims require defensible evidence.



\---



\# 35. JOUS.PROJECT.1 — Project Economics



Project is the primary unit for understanding what AI spending produced.

Project is also the primary context-continuity boundary for builder work.

JOUS.CONTEXT.1 governs Project Memory, Project State, source context, context assembly and execution policy. Project intelligence and Project Economics must remain connected without making a memory engine authoritative for the Jous Project.



Support:



\- project creation,

\- ownership,

\- membership,

\- status,

\- budget,

\- tags,

\- optional client/product context.



Every eligible usage event should belong to:



\- exactly one project,

\- or an explicit Unassigned bucket.



Aggregate:



\- supplier cost,

\- JEAC,

\- customer charge,

\- rewards,

\- savings,

\- model mix,

\- supplier mix,

\- usage over time.



Do not claim ROI unless supported by customer-supplied outcome evidence.



\---



\# 36. Customer Economic Profile



Jous should maintain customer-specific economic context independently of gateway infrastructure.



Potential facts include:



\- customer segment,

\- usage patterns,

\- project context,

\- provider preferences,

\- BYOK relationships,

\- known provider credits,

\- funding method,

\- reward eligibility,

\- economic constraints,

\- policy limits.



Distinguish:



\- customer-entered facts,

\- supplier-reported facts,

\- Jous-observed facts,

\- inferred preferences,

\- negotiated Jous economics.



Material facts used in economic decisions should be reproducible.



\---



\# 37. Rewards Engine



The Reward Rules Engine must be configuration-driven.



Conceptual rule dimensions include:



\- event\_type,

\- funding\_method,

\- customer\_segment,

\- organization,

\- project,

\- model,

\- supplier,

\- route,

\- commercial\_status,

\- JEAC,

\- promotion,

\- spend\_threshold,

\- reward\_rate,

\- fixed\_reward,

\- reward\_cap,

\- funded\_by,

\- starts\_at,

\- ends\_at,

\- status.



Rewards must be reproducible and auditable.



Ordinary rewards should not knowingly create structurally negative direct transaction economics.



Approved negative-margin promotions require explicit promotional/CAC classification.



\---



\# 38. Rewards Marketplace



A broad Rewards Marketplace is:



\*\*DEFERRED from MVP.\*\*



However, the architecture should preserve the ability for future rewards to be funded by:



\- AI providers,

\- cloud providers,

\- databases,

\- hosting platforms,

\- security tools,

\- observability tools,

\- domain providers,

\- communications vendors,

\- developer tools.



MVP may test a small number of manually administered offers.



Do not build a generalized marketplace platform yet.



\---



\# 39. Canonical Request Flow



1\. Customer authenticates.

2\. Customer selects organization and project.

3\. Jous resolves the applicable ExecutionPolicy: JOUS_AUTO, MODEL_STACK or PINNED_MODEL.

4\. Jous checks account and project status.

5\. Jous determines the task's context requirement.

6\. Jous retrieves relevant conversation, Project Memory, Project State, decisions, sources, instructions and Working Context as available.

7\. Jous assembles a bounded ContextPackage with provenance and project isolation.

8\. Jous determines capability requirements and eligible logical model(s) within customer policy.

9\. Jous checks Free eligibility or available Jous Balance/BYOK.

10\. Jous checks commercial eligibility.

11\. Jous determines eligible supplier routes for the allowed logical model(s).

12\. Jous produces or records RouteDecision.

13\. SupplyAdapter executes the request using the approved ContextPackage.

14\. Workspace streams the response.

15\. Jous captures provisional usage and context evidence.

16\. Supplier/gateway returns usage/cost evidence.

17\. Jous creates canonical UsageEvent.

18\. Jous calculates supplier cost and JEAC.

19\. Jous determines customer charge.

20\. Ledger posts customer deduction when applicable.

21\. Project Economics receives attribution.

22\. Spend Intelligence updates.

23\. Rewards Engine evaluates eligibility.

24\. Eligible reward enters appropriate lifecycle state.

25\. Reconciliation confirms or adjusts economic evidence.

26\. Customer-facing context and economic history update according to policy.



\---



\# 40. Failure Rules



\### Failed Request With No Billable Supplier Usage



\- no customer charge,

\- no usage reward.



\### Failed Request With Billable Supplier Usage



Record supplier cost accurately.



Customer charging policy must be explicit and independent from internal supplier cost.



\### Partial / Cancelled Stream



Use actual billable usage where available.



UI must distinguish estimated from finalized economics.



\### Retry / Fallback



Record every upstream attempt needed for JEAC.



Never duplicate customer deductions.



\### Missing Supplier Evidence



Place event in reconciliation-pending state.



Do not finalize dependent reward economics until evidence is resolved according to policy.



\### Correction



Never edit financial history.



Use linked compensating transactions.



\---



\# 41. Reconciliation



Jous must reconcile internal records against supplier evidence.



Detect:



\- missing usage,

\- duplicate usage,

\- price changes,

\- token discrepancies,

\- unreported costs,

\- retry charges,

\- failed-request costs,

\- rebates,

\- credit adjustments,

\- balance discrepancies.



Supplier data does not automatically overwrite Jous Ledger history.



Corrections create adjustment transactions.



\---



\# 42. Gross Contribution



Track economic contribution at:



\- request,

\- task,

\- route,

\- model,

\- supplier,

\- project,

\- customer,

\- organization,

\- time period,

\- Jous-wide level.



Conceptually:



\*\*Gross Contribution  

= Customer Economic Revenue  

− JEAC  

− Rewards  

− Directly Attributable Economic Costs\*\*



Promotional/CAC expense must remain separately identifiable.



\---



\# 43. OSS Foundation



Jous should adopt mature, commercially permissive OSS for commodity capabilities.



\## Portkey AI Gateway — MIT



Primary current gateway plumbing candidate.



Potential responsibilities:



\- multi-provider gateway,

\- retries,

\- fallbacks,

\- provider abstraction.



Portkey does not own Jous economic decisions.



\## LiteLLM Core — MIT



Alternative gateway candidate.



Do not incorporate separately licensed enterprise components without review.



Do not operate Portkey and LiteLLM simultaneously merely for architectural elegance.



Select based on bounded implementation evidence.



\## Vercel AI SDK — Apache-2.0



Use where appropriate for:



\- Workspace streaming,

\- model/provider interface plumbing,

\- frontend AI interaction.



Jous Workspace remains proprietary.



\## OpenMeter — Apache-2.0



Candidate for later metering support.



Do not adopt until it demonstrably reduces implementation/reconciliation risk.



\## Langfuse OSS Core — MIT



Candidate for later observability.



Adopt only after:



\- privacy,

\- prompt retention,

\- tenant isolation,

\- operational cost



are acceptable.



\---



\# 44. OSS Licensing Policy



Default acceptable families:



\- MIT

\- Apache-2.0

\- BSD-2-Clause

\- BSD-3-Clause

\- PostgreSQL License

\- similarly permissive licenses after review.



Explicit review required for:



\- GPL,

\- AGPL,

\- SSPL,

\- BSL,

\- Elastic License,

\- Commons Clause,

\- source-available licenses,

\- non-commercial restrictions,

\- field-of-use restrictions,

\- hosted-service restrictions,

\- branding restrictions,

\- enterprise-only components.



For every material OSS dependency record:



\- project,

\- repository,

\- version,

\- commit,

\- license,

\- NOTICE requirements,

\- modifications,

\- purpose,

\- approval.



Avoid unnecessary forks.



\---



\# 45. Technical Stack



Canonical MVP direction:



\## Frontend



\- Next.js

\- TypeScript

\- React

\- Vercel AI SDK where appropriate



\## Backend



\- FastAPI

\- Python

\- Pydantic



\## Database



\- PostgreSQL

\- separate Jous Supabase project/database



\## Infrastructure



\- Cloudflare

\- GitHub

\- GitHub Actions

\- Resend

\- Webflow for marketing site



\## Payments



\- Stripe or approved equivalent after final validation



\## AI Infrastructure



\- Portkey or LiteLLM selected through bounded evaluation

\- Jous-owned supply adapters

\- HF / Vercel / OpenRouter / BYOK supply routes



\---



\# 46. Domain Boundaries



\## jous.si



Marketing website.



Webflow may own:



\- branding,

\- content,

\- SEO,

\- landing pages,

\- waitlist,

\- campaigns.



\## app.jous.si



Jous product.



Owns:



\- Workspace,

\- Spend Intelligence,

\- Projects,

\- Wallet,

\- Rewards,

\- offers,

\- billing UX,

\- account.



\## api.jous.si



Jous backend/control plane.



Owns:



\- authentication APIs,

\- ledger APIs,

\- supply abstraction,

\- UsageEvents,

\- pricing,

\- JEAC,

\- rewards,

\- routing,

\- reconciliation.



\## docs.jous.si



Developer/API documentation and OSS notices.



\## status.jous.si



Operational status when implemented.



Webflow must never become authoritative for:



\- authentication,

\- balances,

\- rewards,

\- transactions,

\- provider credentials,

\- financial state,

\- pricing,

\- routing,

\- or settlement.



\---



\# 47. Security and Trust



Provider credentials must be:



\- encrypted,

\- access-controlled,

\- redacted from logs,

\- isolated by organization/customer.



Financial operations require:



\- idempotency,

\- audit trails,

\- append-only accounting,

\- explicit authorization.



Observability must not unnecessarily expose:



\- prompts,

\- customer secrets,

\- provider credentials,

\- sensitive economic terms.



Least privilege should apply throughout the system.



\---



\# 48. MVP Non-Goals



Do NOT build in JOUS.MVP.0:



\- full vibe-coding environment,

\- repository coding agent,

\- autonomous software factory,

\- image generation studio,

\- video generation studio,

\- voice generation studio,

\- application hosting,

\- cloud resale,

\- development sandbox,

\- P2P provider-credit trading,

\- unrestricted reward transfer,

\- cash-withdrawable rewards,

\- cryptocurrency/token economy,

\- elaborate loyalty tiers,

\- large Rewards Marketplace,

\- 50 service integrations,

\- enterprise procurement suite,

\- enterprise governance suite,

\- mobile apps,

\- proprietary frontier-model routing before sufficient evidence exists.



Scope discipline is part of the MVP.



\---



\# 49. Engineering Repository Structure



Canonical repository:



`jous/`



Suggested structure:



`apps/web`



Jous Workspace and customer product.



`services/api`



FastAPI control plane.



`packages/ledger`



Financial domain and posting rules.



`packages/rewards`



Reward rules and lifecycle.



`packages/spend`



Spend Intelligence normalization and analytics.



`packages/provider-adapters`



Supplier-neutral adapter contracts and implementations.



`docs/`



Architecture and implementation documentation.



`docs/decisions/`



Frozen architecture decisions.



`tests/`



Cross-domain acceptance and integration tests.



Structure may evolve, but domain ownership boundaries must remain clear.



\---



\# 50. Implementation Sequence



Engineering should proceed through explicit gates.



Do not implement the entire MVP in one autonomous coding task.



\---



\# 51. JOUS.CORE.1A — Foundation Gate



Implement only the structural foundation.



Includes:



\- repository structure,

\- backend service,

\- frontend shell,

\- configuration,

\- environment handling,

\- database connectivity,

\- migrations,

\- User,

\- Organization,

\- OrganizationMembership,

\- Project,

\- context-ready project boundaries,

\- execution-policy-ready architecture,

\- conversation/source-ready architecture,

\- supplier/model abstractions,

\- baseline tests.



Do NOT yet implement:



\- real payments,

\- reward issuance,

\- production inference spending,

\- autonomous routing,

\- customer fund handling,

\- production memory-engine integration,

\- full Project Memory retrieval,

\- complex context optimization.



Acceptance:



\- clean local setup,

\- migrations reproducible,

\- tests pass,

\- no supplier-specific leakage into core domain,

\- no memory-vendor-specific leakage into canonical Project semantics,

\- foundation permits future JOUS_AUTO, MODEL_STACK and PINNED_MODEL execution policies without schema or domain redesign.



\---



\# 52. JOUS.CORE.1B — Ledger Gate



Implement:



\- LedgerAccount,

\- Transaction,

\- LedgerEntry,

\- double-entry posting engine,

\- idempotency,

\- reversals/adjustments,

\- audit linkage.



Acceptance:



Every test financial event balances exactly.



No mutable balance is authoritative.



Historical entries cannot be silently edited.



\---



\# 53. JOUS.CORE.1C — Wallet Gate



Implement:



\- Wallet,

\- Jous Balance semantics,

\- reward account separation,

\- available/pending concepts where required,

\- balance derivation from ledger,

\- wallet statement API.



Use test/simulated funding initially.



Acceptance:



Wallet state can always be reconstructed from ledger postings.



\---



\# 54. JOUS.SUPPLY.2 — Supply Implementation Gate



Implement:



\- Jous Model Registry,

\- SupplyAdapter contract,

\- SupplyQuote,

\- RouteDecision,

\- normalized UsageEvent,

\- commercial status,

\- supplier inventory primitives.



Initial adapters:



1\. Hugging Face

2\. Vercel

3\. OpenRouter

4\. BYOK



Begin with test credentials and controlled execution.



Acceptance:



The same logical Jous model can execute through more than one eligible supplier without changing Jous domain semantics.



\---



\# 55. JOUS.FREE.1 — Free Gate



Implement controlled free inference.



Includes:



\- free route eligibility,

\- free limits,

\- UsageEvents,

\- project attribution,

\- supplier cost capture,

\- $0 customer charge,

\- promotional subsidy classification,

\- abuse controls.



Acceptance:



Jous can explain exactly what every free request cost Jous and why it was free to the customer.



\---



\# 56. JOUS.USE.1 — Workspace Gate



Implement focused multi-model Workspace.



Includes:



\- streaming chat,

\- project selection,

\- execution-policy selection,

\- Jous Auto basic policy,

\- model-stack and pinned-model controls as approved for the gate,

\- project context continuity,

\- bounded ContextPackage assembly using the approved JOUS.CONTEXT implementation for this gate,

\- usage display,

\- economic event linkage.



Acceptance:



A customer request creates one reconstructable chain:



\*\*Request → ContextPackage → ExecutionPolicy → RouteDecision → Supplier Execution → UsageEvent → Project Attribution\*\*



\---



\# 57. JOUS.SPEND.1 — Spend Intelligence Gate



Implement:



\- normalized spend,

\- project spend,

\- supplier/model spend,

\- time-period views,

\- basic external/manual spend capture where justified,

\- savings evidence model.



Acceptance:



Displayed settled spend reconciles to canonical economic records.



\---



\# 58. JOUS.REWARD.1 — Rewards Gate



Implement:



\- RewardRule,

\- reward lifecycle,

\- funding source,

\- caps,

\- Usage Rewards,

\- Funding Bonus support,

\- promotional reward support,

\- ledger postings,

\- reversals.



Acceptance:



Every reward can answer:



\- why it was issued,

\- what rule issued it,

\- what funded it,

\- what event caused it,

\- and what ledger entries represent it.



\---



\# 59. JOUS.PAY.1 — Payment Gate



Only after economic/legal approval.



Implement approved funding path using test mode first.



Includes:



\- funding intent,

\- processor event,

\- settlement,

\- fees,

\- failure,

\- refund,

\- dispute,

\- reconciliation,

\- Jous Balance ledger posting.



Acceptance:



Processor activity and Jous Ledger reconcile without manual balance mutation.



\---



\# 60. JOUS.ROUTE.1 — API Gate



Implement narrow OpenAI-compatible Jous API.



It must use the same:



\- authentication,

\- organization/project model,

\- Model Registry,

\- SupplyAdapters,

\- UsageEvents,

\- JEAC,

\- ledger,

\- rewards,

\- Spend Intelligence.



Acceptance:



Workspace and API usage produce economically equivalent canonical records.



\---



\# 61. JOUS.INTELLIGENCE.1 — Economic Routing Gate



Only after sufficient economic evidence exists.



Implement proprietary effective-cost recommendations using:



\- capability,

\- quality,

\- JEAC,

\- reliability,

\- latency,

\- customer constraints,

\- provider economics,

\- reward economics.



Begin offline or shadow mode.



Acceptance:



Jous can demonstrate improved expected customer economic value without violating customer-declared constraints.



Production activation requires explicit approval.



\---



\# 62. JOUS.BETA.1 — Beta Gate



Target approximately 50 qualified builders.



Measure:



\- activated users,

\- Free → funded conversion,

\- monthly routed spend,

\- project attribution rate,

\- average JEAC,

\- customer effective savings,

\- reward cost,

\- gross contribution,

\- supplier mix,

\- funding mix,

\- retention,

\- meaningful activity moved through Jous.



The beta should answer:



> Does Jous create enough economic value that serious AI builders change their behavior?



\---



\# 63. Canonical Economic Acceptance Test



For an individual AI task, Jous must eventually be able to reconstruct:



1\. user,

2\. organization,

3\. project,

4\. logical Jous model,

5\. route decision,

6\. supplier,

7\. supplier model,

8\. supplier usage,

9\. supplier cost,

10\. gateway/platform cost,

11\. funding overhead,

12\. JEAC,

13\. customer charge,

14\. customer savings where defensible,

15\. reward,

16\. reward funding source,

17\. promotional subsidy where applicable,

18\. gross contribution,

19\. commercial eligibility,

20\. ledger transactions.



The same data must aggregate consistently to:



\- project,

\- customer,

\- organization,

\- supplier,

\- and Jous-wide views.



\---



\# 64. Development Agent Policy



Codex is the primary canonical implementation agent.



Claude Code may be used as a secondary reviewer.



Rapid prototyping tools may be used for UI exploration but must not become authoritative for:



\- ledger,

\- financial state,

\- rewards,

\- pricing,

\- supplier economics,

\- reconciliation,

\- or economic routing.



GitHub is the source of truth.



Every implementation gate should:



1\. start from clean `main`,

2\. create a bounded change,

3\. include tests,

4\. produce an implementation report,

5\. pass review,

6\. then commit.



Do not allow coding agents to expand product scope without an approved architecture decision.



\---



\# 65. Implementation Guardrails



Engineering must NOT:



\- hard-code supplier dependence above adapters,

\- hard-code a permanent reward percentage,

\- treat supplier price as complete JEAC,

\- combine purchased funds and rewards,

\- mutate historical ledger entries,

\- silently rewrite reconciled usage,

\- assume zero customer charge means zero Jous cost,

\- bypass commercial eligibility,

\- hide promotional subsidies,

\- automatically convert customer funding into supplier credits,

\- optimize only for Jous margin,

\- or build deferred product surfaces.



\---



\# 66. Launch and Legal Gate



Before public customer funds or economically meaningful rewards are enabled:



\- funding structure must be reviewed,

\- reward semantics must be reviewed,

\- customer disclosures must be approved,

\- supplier commercial rights must be confirmed,

\- payment/refund/dispute flows must be validated,

\- privacy/security controls must pass review,

\- reconciliation must pass test scenarios.



Technical success alone does not authorize financial launch.



\---



\# 67. Final MVP Decision



Jous MVP will be:



\*\*A focused economic operating layer for serious AI builders.\*\*



It will combine:



\- controlled free AI acquisition,

\- multi-model AI access,

\- Jous Balance,

\- append-only double-entry ledger,

\- Spend Intelligence,

\- Project Economics,

\- dynamic Jous Rewards,

\- supplier-neutral execution,

\- JEAC,

\- BYOK,

\- and a focused Jous Workspace.



It will reuse commodity infrastructure while keeping Jous's differentiated economic system proprietary.



It will not attempt to become an all-purpose AI creation platform during MVP.



The product should prove one thing exceptionally well:



> Jous can make the economics of building with AI materially better for the customer.



\---



\# 68. Canonical Decision Chain



Implementation authority should be read in this order:



1\. `JOUS.SUPPLY.1`

2\. `JOUS.ECON.1`

3\. `JOUS.CONTEXT.1`

4\. `JOUS.MVP.0`

5\. Gate-specific implementation specification

6\. Code and tests



If implementation discovers a material contradiction with an approved decision, engineering should stop and create a new decision or amendment rather than silently changing the architecture.



\---



\# 69. First Engineering Gate



The first coding gate after this specification is frozen is:



\# JOUS.CORE.1A



Foundation only.



No real customer funds.



No production reward issuance.



No uncontrolled AI spend.



No complex routing.

No production memory engine.

No full context-retrieval implementation.

The foundation must preserve the Project Context and Execution Policy seams required by JOUS.CONTEXT.1.



The goal is to create the smallest trustworthy foundation on which the Jous economic system can be built.



\---



\# END — JOUS.MVP.0 v2





---

# 52. 2026-10-18 MVP Product Clarification — Credible Work Economics

This clarification is additive to JOUS.MVP.0 and does not reopen frozen CORE.1A implementation increments.

## 52.1 Canonical MVP outcome

Jous must optimize the economics of **credible completed work**, not merely the price of tokens or the cheapest available model route.

A lower-priced route is not economically better when loss of project context, retries, escalation, rework, or an unusable result causes a higher effective task cost.

Canonical principle:

> **The economic unit Jous should optimize is the credible completed task, not the token.**

The MVP customer loop is therefore:

**Project → Persistent Context → Task → Context Requirement → Context Package → Logical Model → Supplier Route → Execution → Credible Result → Usage/Economic Evidence → Project Economics**

The existing ordering remains authoritative: Project/customer policy and context requirements are resolved before logical-model and supplier economic optimization.

## 52.2 Project continuity is an MVP requirement

Project Context / Project Memory is not an optional convenience layer. It is required to preserve credible work when Jous routes successive tasks across different logical models or suppliers that do not share native conversational memory.

The MVP must demonstrate that a project can accumulate authoritative decisions, constraints, artifacts and current state; a later task can be routed to a different eligible model/supplier; Jous can assemble the relevant provenance-aware context without requiring the customer to restate the project; and the resulting work remains consistent with the project's authoritative context.

Jous must preserve the distinction between source context, derived context and provider-native memory. Provider-native memory may be used behind replaceable adapters, but it must not become the authoritative Project Context boundary.

## 52.3 Credible-work economics

Spend Intelligence and Project Economics should progressively account for the economics of successful work, including where measurable:

- inference and supplier cost;
- context assembly and context-delivery cost;
- funding/gateway overhead;
- retries and fallback;
- model escalation;
- failed or rejected outputs;
- rework attributable to insufficient context;
- and reusable-context loss or reconstruction cost.

The MVP does not require a universal automated quality score. It does require enough evidence to distinguish raw execution cost from the effective cost of obtaining an accepted/credible result.

## 52.4 Model selection and supplier selection remain separate

Jous first determines an eligible logical model or model stack using task, capability, customer policy and context requirements. It then chooses an eligible supplier route using economic and operational evidence.

A supplier route must never silently change or discard required Project Context merely because it is cheaper.

## 52.5 MVP demonstration acceptance criterion

A canonical MVP demonstration should show:

1. a customer authenticates and opens a Project;
2. the Project contains persistent authoritative context;
3. one model performs work using that context;
4. a later task is routed to a different eligible model and/or supplier;
5. Jous automatically assembles the relevant Project Context for that task;
6. the second model produces work consistent with the project's retained decisions and constraints;
7. Jous records the logical model, supplier route, context usage, inference usage and economic evidence;
8. Project Economics shows the effective cost of the work and a defensible comparison/saving where available.

A demo that only routes a prompt to the cheapest API without preserving project continuity does **not** satisfy the Jous MVP thesis.

## 52.6 Authentication decision

For MVP, Jous will **INTEGRATE Supabase Auth** for commodity identity and login management rather than build a proprietary authentication system.

Supabase Auth may own authentication concerns such as signup/login, session/token management, email verification, password reset and supported OAuth flows.

Jous remains authoritative for application authorization and economic access, including Organizations, memberships/roles, Projects, wallets/balances, ledger authority, rewards, provider credentials and economic permissions. Authentication metadata must not become the financial or authorization source of truth.

## 52.7 Supply benchmark interpretation

The tested supplier/gateway set includes Hugging Face, Vercel AI Gateway and OpenRouter. The current benchmark evidence remains governed by JOUS.SUPPLY.1:

- Hugging Face is the preferred initial economic/open-model supply candidate based on observed benchmark economics, including no observed Hugging Face funding/platform surcharge on the tested credit purchase;
- Vercel AI Gateway is a strong managed routing/resilience route;
- OpenRouter is a strong broad marketplace/fallback/market-intelligence route, with observed funding overhead included in JEAC;
- all remain replaceable supply routes, not owners of Project Context or the Jous customer relationship.

This supplier ordering is evidence-driven and revalidatable, not a permanent exclusivity decision.



---

# 53. 2026-10-23 MVP Roadmap Clarification — Workspace Acceleration, Economic Routing and Routing R&D

This clarification is additive. It does not renumber, replace, or reopen the approved implementation gates in Sections 51–62, and it does not reopen frozen CORE.1A work.

## 53.1 Product-capability roadmap

The MVP capability progression should be understood as:

**CORE Foundation → Economic Foundation → Context Foundation → Supply & Execution → Workspace MVP → Outcome Evidence → Jous API/Economic Execution → Economic Intelligence → Beta**

This product-capability view does not create new implementation gates. The existing gate sequence remains authoritative.

In particular, **Jous Auto V1 belongs inside JOUS.USE.1**, and outcome evidence is accumulated across USE.1, SPEND.1 and ROUTE.1 rather than requiring a new standalone gate at this time.

## 53.2 Workspace build-vs-adopt boundary

Jous must BUILD the differentiated Jous Workspace experience, including Projects, Project Context experience, execution-policy controls, Jous Auto, Model Stack, Pinned Model, usage/economic visibility, Spend Intelligence and Project Economics interactions.

Before rebuilding commodity chat infrastructure, the Workspace gate should evaluate commercially permissive reusable components, including:

- shadcn/ui primitives;
- shadcn chatbot/template patterns where suitable;
- Vercel AI SDK for streaming and AI interaction plumbing;
- commodity message/composer, Markdown/code, tool-rendering, loading/error, form, table and chart primitives where they satisfy Jous requirements.

Adoption of these components does not transfer product authority. Jous owns Workspace behavior, Project Context semantics, economic explanations, execution policy and customer economic experience.

Candidate status is not dependency approval. Exact components and versions must pass the dependency-admission process when the corresponding implementation gate requires them.

## 53.3 Jous Auto V1

Jous Auto V1 should be deterministic, versioned, auditable and explainable before Jous attempts proprietary learned routing.

Its decision ordering remains subordinate to JOUS.CONTEXT.1 and JOUS.SUPPLY.1:

**Task → Project/Customer Policy → Context Requirement → Context Package → Capability Requirement → Eligible Logical Models → Eligible Supplier Routes → Jous Economic Evaluation → RouteDecision / permitted execution → Supplier Execution**

Jous Auto V1 may use approved evidence such as capability, context-window requirements, customer/project policy, commercial eligibility, supplier availability, provider pricing, gateway/funding overhead, reliability, retry/fallback economics and other approved JEAC inputs.

A gateway may execute delegated mechanical behavior such as transport selection, retry, failover, load balancing or health-based exclusion within Jous policy. It must not silently replace or reinterpret Jous-owned economic or execution-policy authority.

This clarification does not introduce a new canonical domain entity. Existing RouteDecision and other approved domain vocabulary remain authoritative unless separately amended.

## 53.4 Outcome evidence

Jous should progressively capture evidence needed to evaluate the economics of credible completed work, including where available:

- project and workload/task class;
- context requirement and context supplied;
- logical model and supplier/provider route;
- inference, context, gateway and funding economics;
- latency;
- retries, fallback and escalation;
- execution success/failure;
- validation or acceptance evidence;
- completion grouping;
- rework where measurable;
- and effective completion cost.

Outcome evidence is cross-cutting evidence for Spend Intelligence, Project Economics and later economic intelligence. It does not require a universal automated quality score.

## 53.5 Routing R&D boundary

Routing research is non-authoritative until explicitly promoted through an approved production gate.

Candidate research systems may include RouteLLM, UIUC LLMRouter, vLLM Semantic Router, LeanCTX, Future AGI or later routing/evaluation projects.

The research progression is:

**Routing R&D → candidate policies/signals → offline validation → shadow evaluation where approved → explicit production approval**

Research systems may generate evidence or candidate policies. They must not directly become the production economic router, alter customer economic authority, or silently override Jous decisions.

Canonical rule:

> **Commodity routing infrastructure executes routes. Routing research generates evidence. Jous owns the economic decision.**

## 53.6 Classification extension

In addition to BUILD, ADOPT, INTEGRATE and DEFER, Jous uses:

### RESEARCH

A component or technique may be studied, benchmarked or used in isolated R&D but is neither an approved production dependency nor production authority.

Moving from RESEARCH to production requires the same explicit architecture, dependency, security, license, data-boundary and implementation approval applicable to other production components.

## 53.7 Relationship to JOUS.INTELLIGENCE.1

JOUS.INTELLIGENCE.1 remains the production gate for proprietary effective-cost intelligence after sufficient evidence exists.

The intended evolution is:

**deterministic Jous Auto V1 → accumulated outcome/economic evidence → routing R&D → offline/shadow candidate intelligence → explicit approval → production Jous intelligence**

This preserves the existing MVP non-goal against proprietary frontier-model routing before sufficient evidence exists.



---

# 54. Post-Increment-G Clarification — Completion Economics Authority Boundary

This clarification is additive. It does not reopen, modify, or reinterpret frozen CORE.1A or Increment G implementation history, and it does not authorize runtime execution.

## 54.1 Target economic unit

Jous continues to optimize toward the economics of **credible completed work**.

The long-term economic objective is to measure and improve the effective cost of obtaining an accepted, credible outcome—not merely token price, request price, or the cost of an individual model invocation.

Conceptually:

**Project → Task → Execution Attempt(s) → Credible Completion → Acceptance Evidence → Attributed Total Cost → Cost per Successful Outcome**

This target is consistent with the credible-work economics and outcome-evidence direction established in Sections 52 and 53.

## 54.2 Current MVP authority boundary

The current MVP architecture may progressively record task, context, logical-model, supplier-route, execution, usage, retry/fallback, validation/acceptance, and economic evidence where the governing implementation gates authorize those records.

However, the current approved contracts do **not by themselves establish a complete authoritative completion-economics model**.

Jous must not claim authoritative cost per successful task/completion merely because individual execution and usage records exist.

Authoritative completion economics requires separately approved contracts that can bind, at minimum:

- a task or other governed unit of work to its completion grouping;
- every attributable execution attempt to that completion;
- the applicable success, validation, or acceptance evidence;
- retries, fallback, escalation, and measurable rework attributable to the completion;
- the economic/pricing decision and its version or policy basis;
- the actual usage and directly attributable economic costs; and
- the final completion disposition needed to determine whether the outcome qualifies as successful/credible.

## 54.3 Evidence is not authority

Outcome evidence may be accumulated before the complete completion-economics contract exists.

Such evidence is useful for Spend Intelligence, Project Economics, routing research, and later economic intelligence, but partial evidence must not be promoted into stronger economic authority than its governing contracts support.

In particular:

- an execution success is not automatically a credible completed task;
- a provider response is not automatically customer acceptance;
- a retry is not automatically attributable to model or context failure;
- a collection of UsageEvents is not automatically a complete task cost;
- and a calculated completion-cost estimate is not automatically an authoritative financial or routing fact.

Where evidence is incomplete, Jous should preserve the distinction between **observed**, **estimated/derived**, and **authoritatively established** economics.

## 54.4 Future contract requirement

Before Jous uses cost per successful outcome as authoritative production routing intelligence, pricing authority, savings evidence, or customer-facing completion economics, the relevant implementation gate must explicitly define and approve the required completion lineage, attempt attribution, acceptance/success evidence, economic-decision linkage, and reconciliation semantics.

This clarification does not create a new implementation gate or canonical domain entity. The governing roadmap and gate-specific specifications determine where those contracts are introduced.

## 54.5 MVP interpretation

The MVP may demonstrate increasingly strong outcome economics as evidence becomes available, including defensible effective-cost comparisons where supported.

The acceptance criterion is not that the MVP already possesses universal authoritative cost-per-outcome accounting. The requirement is that the architecture preserves the evidence and authority boundaries needed to evolve toward it without treating token cost or isolated request cost as the final economic truth.

Canonical rule:

> **Cost per credible outcome is the target economic metric; it becomes authoritative only when completion, attempt, acceptance, and economic evidence are governed by approved contracts.**

---

# 55. Progressive Customer Adoption, BYOK and Economic Access

This section records the CTO-approved customer adoption sequence and clarifies how customer-owned provider access and Jous-qualified supply fit the existing supplier-neutral control plane. It is additive to the frozen implementation history: it does not activate a route, change E1C authorization, or authorize provider credentials or execution.

## 55.1 Adoption sequence

Jous must create economic value without requiring customers to replace their existing provider relationships:

1. **CONNECT** — The customer connects supported provider API credentials or equivalent supported machine-to-machine authorization, or begins through eligible Direct-Jous supply.
2. **CONTEXT** — The customer and Jous establish which project/task context may be used, where it resides, and the applicable handling policy.
3. **UNDERSTAND** — Jous normalizes attributable usage and presents defensible project-level economic evidence with its provenance.
4. **OPTIMIZE** — Jous evaluates eligible alternatives and identifies economically better routes; recommendations do not themselves authorize execution.
5. **AUTHORIZE** — The customer may explicitly authorize deterministic Jous Auto within a customer-approved supply envelope.
6. **EXPAND** — The customer may optionally permit additional customer-authorized providers, Jous-qualified supply, models, suppliers, or capabilities.

Customers are not required to consolidate provider relationships or purchase inference through Jous before receiving value from supported attribution, usage normalization, and economic evidence.

## 55.2 BYOK scope

BYOK means supported provider API credentials or equivalent supported machine-to-machine provider authorization. It does not include consumer subscriptions such as ChatGPT, Claude, or Gemini subscriptions unless a provider later exposes a supported programmatic authorization mechanism for that use. Provider API use must remain distinct from consumer application or subscription activity that Jous cannot observe or control.

Customer credentials are customer-owned authority. They must be stored and resolved through an approved secure, scoped, auditable, and revocable server-side credential mechanism. Secrets do not belong in funding-authority or other economic records; those records may bind an opaque credential-authority reference.

## 55.3 Economic execution modes

These modes are economically distinct but use the same Jous-owned execution and evidence boundaries:

### CUSTOMER-DIRECT / BYOK

The customer owns the provider relationship and bears the provider cost. Jous may provide project/workload attribution, usage normalization, economic evidence, recommendations, and routing that the customer has authorized. Customer-paid provider spend must not create Jous supplier-expense or supplier-accrual ledger entries.

### JOUS-ROUTED BYOK

Jous selects an authorized route using customer-owned provider credentials. The customer remains the provider cost bearer; Jous owns the authorized economic routing decision, not the underlying provider expense. This mode does not authorize Jous to charge or accrue the customer's provider cost as Jous-borne supply.

### JOUS-QUALIFIED / JOUS-BORNE SUPPLY

Jous selects and uses supply only where the applicable Jous funding, credential, technical, and commercial authority permits execution. Existing E1C processor-backed authorization remains the dispatch boundary and is unchanged by this product definition.

## 55.4 Economic provenance

Project Economics must preserve provenance and must not present every computed cost as an authoritative customer invoice amount:

- **COMPUTED / ESTIMATED COST** — derived from applicable pricing evidence and measured usage;
- **PROVIDER-REPORTED COST** — cost evidence reported by the provider, when available; and
- **RECONCILED COST** — cost matched against sufficiently authoritative provider billing evidence.

Customer-specific negotiated rates, discounts, credits, tiers, cache treatment, and billing adjustments may make these amounts differ. Project Economics must expose the applicable evidence and provenance rather than collapse them into a misleading single value. A computed assessment is not, by itself, an invoice, customer charge, or reconciled bill.

## 55.5 Jous Auto authority

Jous Auto is Jous-owned economic decision intelligence. For the MVP it must be deterministic, versioned, auditable, and explainable. It must not delegate Jous economic authority to Vercel Auto, OpenRouter fallback/routing behavior, or another gateway's automatic routing.

Jous Auto may operate only within customer-approved supply permissions and must require commercial eligibility as well as technical eligibility. Logical model choice remains separate from supplier choice. When the customer explicitly authorizes it, the eligible search space may include both customer-owned provider access and Jous-qualified supply. Customer policy constrains optimization; Jous optimizes only within those constraints.

## 55.6 Shared execution and economic engine

Workspace, a future OpenAI-compatible Jous API, and other approved execution entry points converge on the same Jous-owned semantics:

**Authorization → RouteDecision → Execution → UsageEvent → EconomicReceipt → Ledger / reconciliation evidence**

An API or SDK is another entry point to the same control plane, not a second routing or accounting authority. MCP remains complementary economic-intelligence and action/context integration; it is not the primary high-throughput inference transport.

## 55.7 Current implementation sequence

The current intended sequence is:

1. **V1.5A-2** — Customer-safe Project Economics read model and UI.
2. **BYOK.1A** — Customer provider connection and credential-lifecycle foundation.
3. **BYOK.1B** — CUSTOMER_DIRECT execution and economic attribution.
4. **AUTO.1** — Customer-approved supply policy and explicit commercial eligibility.
5. **AUTO.2** — Deterministic Jous Auto across authorized, eligible supply.

**Independent gated track:** V1.4G-2 DeepInfra Direct economic-route admission may proceed only after its external evidence gate closes; it is not a prerequisite for the BYOK/AUTO sequence above.

**Future MVP:** OpenAI-compatible Jous API as another front door to the same execution and economic engine, after the Workspace economic path is proven.

This sequence does not authorize route activation, credential provisioning, or changes to E1C. Unless separately authorized, MCP execution expansion, Rewards Marketplace, autonomous/learning routing, and outcome-based optimization remain post-MVP.

Direct-Jous/freemium execution is a separately scoped and authorized MVP workstream using the same economic engine; this document assigns it no new milestone number. Broad multimodal provider rollout also requires separate authorization.

## 55.8 Product position and parallel entry paths

Jous is the **economic layer for AI spend**. Its canonical promise is:

> **Make every AI dollar go further.**

Jous may orchestrate suppliers while remaining vendor-neutral. It is not an inference provider, proprietary model provider, merely an AI gateway or model router, a chatbot, a model marketplace, or a customer-memory warehouse. The economic decision should ultimately answer: **How should the customer's next authorized AI dollar be spent?**

Customers have two parallel entry paths:

- **CUSTOMER-AUTHORIZED PROVIDER CONNECTION:** Begin with provider relationships/accounts the customer already owns and progressively use Jous for provider connection, context orchestration, economic visibility, optimization, authorized Jous Auto, and optional Jous-qualified supply.
- **DIRECT JOUS:** Sign up without first creating or connecting an account with each underlying AI provider. Subject to Jous commercial authority and route admission, the customer may use eligible Jous-qualified supply.

These paths converge. Direct-Jous customers are not permanently limited to Jous-qualified supply, and customer-authorized connections are not a prerequisite for becoming a Jous customer. A customer-approved supply universe may eventually contain both customer-authorized connections and Jous-qualified supply. For every route, funding authority, credential authority, account owner, cost bearer, commercial eligibility, and accounting treatment remain explicit. Customer-direct provider expense is not Jous supplier expense.

> **How a customer enters Jous must not determine the permanent boundary of the customer's available AI supply.**

## 55.9 Customer-authorized provider connections

The architectural term is **CUSTOMER-AUTHORIZED PROVIDER CONNECTION**. “BYOK” may remain shorthand, but Jous must not assume every provider requires a customer to paste an API key. Depending on what a provider supports, connection mechanisms may include API keys, service-account or workload credentials, OAuth/delegated authorization, provider-linked authorization or billing, cloud IAM, or equivalent machine-to-machine mechanisms. These are architectural categories, not claims that Jous currently supports each mechanism.

Initial high-priority product-direction targets are the **OpenAI API**, **Anthropic / Claude API**, and **Google Gemini API**. These integrations are not represented as implemented. Consumer subscriptions do not automatically grant API access: a ChatGPT subscription is not automatically OpenAI API access; a Claude consumer subscription is not automatically Anthropic API access; and a Gemini consumer subscription is not automatically Gemini API access. Jous may direct customers to the provider's supported programmatic setup where needed.

Provider connection friction is a product and supply qualification consideration. Future evaluation may consider supported authorization, onboarding friction, credential scope, revocation, organization/project scoping, billing visibility, usage evidence, capability/model discovery, security, account ownership, and commercial suitability. Low friction never weakens tenant isolation, secret handling, revocation, credential scoping, customer authorization, or auditability.

The conceptual connection journey is:

**CONNECT PROVIDER → authorize/provide supported credential → verify authorization → bind to the correct customer organization → determine usable capabilities where feasible → apply customer policy → permit observation, recommendation, or routing only when separately authorized.**

## 55.10 Direct-Jous freemium and its economic authority

The Direct-Jous acquisition path is intended to support a **bounded freemium** experience. A customer may sign up, create/use a project, perform a limited set of supported AI tasks, and receive eligible Jous-qualified free or economically bounded supply without first connecting an external provider account. This can reduce acquisition friction, demonstrate the Jous project/context/economic experience, and provide a path to additional capabilities and supply.

No exact quota or free route is defined or authorized here. Future limits may apply to usage, requests, tokens, context size, capabilities, routes/models, concurrency, image, audio, video, or other economically relevant use. A free customer never implicitly authorizes unlimited Jous-borne supplier expense. Future economic controls may include user/account, organization, project, or time-period allowances; capability/route limits; maximum Jous-borne exposure; abuse, rate, and concurrency controls; and promotional-credit authority. No production values are set by this section.

“Free to the customer” is not synonymous with “zero cost to Jous.” Future records must distinguish at least:

- **PROVIDER-FREE SUPPLY:** the qualified supplier charges zero for the applicable use within an authorized allowance;
- **JOUS-FUNDED PROMOTIONAL SUPPLY:** Jous bears supplier cost while charging the customer zero for an authorized promotion; and
- **PARTNER / CREDIT-FUNDED SUPPLY:** an authorized provider/partner credit, promotion, reward, committed capacity, sponsorship, or equivalent source funds the execution.

These sources must not collapse into a generic free accounting state. Customer price may be zero while underlying economic cost is non-zero; usage and economic evidence remain measurable.

Jous Free has two complementary upgrade paths: **CONNECT EXISTING AI**, where the customer connects eligible customer-authorized supply and keeps using Jous as the economic/orchestration layer; and **UPGRADE THROUGH JOUS**, where the customer receives additional paid Jous-qualified supply/capabilities without independently establishing every underlying supplier relationship. A customer may combine free eligible, customer-authorized, and paid Jous-qualified supply in one customer-approved supply universe. Jous Free, customer-direct/BYOK, and paid Jous-qualified execution use the same core economic system; free is not a separate economic system.

## 55.11 Capability-neutral economics and measurable units

Text inference is Vertical 1, not the permanent boundary of the Jous economic layer. Jous economically orchestrates a **required capability**; models, providers, and suppliers are eligible implementations/routes for that capability. A project should not need redesign because its underlying model, provider, or supplier changes.

Future capabilities may include general text, reasoning, coding, embeddings, image generation/editing, speech generation, transcription, audio processing, video generation/editing, multimodal understanding, and other AI capabilities. This section creates no production capability IDs.

The long-term economic evidence architecture must not assume all AI consumption is token-priced text. Applicable measured units may include input/output/cached tokens, images, generated-video seconds, audio minutes, characters, requests, compute duration, economically relevant storage/retrieval, or other provider-defined units. This section defines no generalized usage schema.

## 55.12 Context portability and customer context ownership

Jous must not assume provider-native conversation or session state is portable. A session identifier from one provider does not establish the context another provider needs to continue a project or task. When an authorized task may move between eligible models/providers, Jous needs a provider-neutral **CONTEXT ENVELOPE** representing or referencing the authorized context necessary for that task. Provider adapters may translate/render that envelope into the selected route's request format.

Conceptually, a Context Envelope may identify or reference the project objective and instructions, current task, relevant prior decisions and task outputs, authorized artifacts/documents, selected relevant conversation/history, context provenance/version, sensitivity, customer data-handling policy, and placement/region restrictions where applicable. This establishes no final schema or serialization format.

Jous owns the context orchestration required for economic execution; it need not own all customer memory. Durable context may remain in the customer's application, IDE, database/data store, enterprise memory platform, approved external memory provider, or another explicitly authorized source. The Workspace MVP may retain the bounded project/task context it already requires. Future API/MCP/context integrations may reference or retrieve customer-controlled context rather than require wholesale migration to Jous. This section does not authorize a memory platform, vector database, or RAG system.

## 55.13 Context-aware switching and eligibility before price

If a customer is part-way through a project and Jous identifies another eligible model/provider for a later task, Jous must not assume the new provider knows the prior provider's conversation. Subject to customer authorization and policy, the conceptual path is:

**existing project/context sources → select relevant authorized task context → construct/version provider-neutral Context Envelope → apply context/data policy → evaluate eligible routes → render through the selected provider adapter → execute using the newly selected eligible route.**

Context can materially change effective task economics. A model/provider with a lower advertised inference price may cost more for a task if it requires substantially more context to be supplied, retrieved, or reconstructed. Future economic evaluation may consider execution/model cost, supplier cost, context volume and input cost, retrieval/preparation cost, capability/quality requirements, and other authorized evidence. No production formula is defined here.

Jous Auto must never send customer context to a route merely because that route is cheaper. Before economic ranking, applicable eligibility gates are evaluated in this conceptual order:

**CAPABILITY ELIGIBILITY → CUSTOMER SUPPLY PERMISSION → CONTEXT / DATA POLICY → PRIVACY / SENSITIVITY REQUIREMENTS → REGION / PLACEMENT REQUIREMENTS WHERE APPLICABLE → COMMERCIAL ELIGIBILITY → TECHNICAL ELIGIBILITY → ECONOMIC OPTIMIZATION.**

Only candidates passing the applicable gates participate in economic optimization. MVP decisions remain deterministic, versioned, and auditable. This section does not change current route-selection implementation.

## 55.14 Heterogeneous supply authority and economic provenance

When explicitly authorized, Jous Auto may evaluate a heterogeneous supply universe containing free eligible Jous supply, customer-authorized/BYOK supply, and paid Jous-qualified supply. These categories are not economically or accountingly identical. Each candidate preserves applicable evidence for capability, model, supplier/provider, account owner, credential and funding authority, cost bearer, customer price, underlying supplier cost, commercial status, context/data permission, technical eligibility, and route admission. Jous Auto selects only from candidates that pass required eligibility gates.

Customer price and underlying supplier cost remain distinct. Preserve the existing provenance categories **COMPUTED / ESTIMATED COST**, **PROVIDER-REPORTED COST**, and **RECONCILED COST**. Customer-specific negotiated rates, discounts, credits, tiers, cache treatment, promotions, and billing adjustments may cause them to differ. A computed cost is not automatically a customer invoice, and customer-direct expense must not be posted as Jous supplier expense.

Jous-qualified supply can expand the customer's available capability universe without requiring the customer to create/manage an account with every underlying supplier, subject to Jous commercial authority, route admission, customer permission, context/data policy, and capability eligibility. Customer-authorized provider connection is an adoption mechanism, not the permanent boundary of available supply.

## 55.15 Shared engine and implementation limits

Preserve the same core execution/economic authority for Workspace, a future OpenAI-compatible Jous API, customer-authorized provider execution, Direct-Jous execution, and other approved entry points:

**customer authorization → capability requirement → context authorization / Context Envelope → eligible supply universe → economic route evaluation → RouteDecision → Execution → UsageEvent → EconomicReceipt → Ledger / reconciliation evidence.**

Do not create separate BYOK, freemium, Direct-Jous, or Jous Auto accounting engines. MCP remains complementary and is not automatically the primary high-throughput inference transport.

This documentation amendment authorizes no provider connection or credential-vault implementation; OpenAI, Anthropic, Gemini, OAuth, provider-linked billing, or cloud IAM integration; freemium limits, free-route activation, or promotional-credit provisioning; Context Envelope service/persistence, vector database, RAG, or memory platform; multimodal execution/adapters, new production capability IDs, or generalized usage-schema changes; database/migration or E1C changes; CUSTOMER_DIRECT dispatch; route activation; DeepInfra G-2; managed infrastructure access; provider calls; or dependency additions. All require their own authorization.
