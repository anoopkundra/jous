# Supplier contract boundary

This Python package holds the supplier-neutral request/outcome contracts,
source-owned route admission catalog, provisional local token budget, and
provider adapters.

Logical model identity, supplier route identity, and supplier-specific model
identifiers must remain separate. Model selection and supplier selection are
separate decisions. Future supplier implementations remain replaceable below
this boundary; no provider SDK is required here.

JOUS_AUTO, MODEL_STACK, and PINNED_MODEL are future execution-policy vocabulary,
not implemented behavior. Ordered model preferences and explicit permission for
pinned cross-model fallback remain customer policy.
# V1.2 offline supplier boundary

The `jous_supply` package contains neutral request/outcome contracts, a
source-owned admission catalog, provisional local token counting and a bounded
HF wire adapter. The HF/Qwen3-32B/DeepInfra route is **not operationally eligible**:
`HOSTED_TOKEN_TEMPLATE_AUTHORITY_UNRESOLVED`. Configuration and credentials do
not alter that admission decision. Product route selection rejects the route
before E1C, credential resolution, or adapter invocation. If a future reviewed
admission change enables it, the adapter supports one authenticated, pinned
request and has no retry or provider fallback.

`exercise_offline()` accepts only an in-memory HTTPX MockTransport and cannot
open a provider socket. Production composition never uses that seam. The HF
adapter accepts only the server-resolved HF credential and exact server-owned
route identity; the OpenRouter adapter similarly accepts only its resolved
credential and a separate offline-only Gemma/DeepInfra route fixture. That
fixture is deliberately absent from the production route catalog and cannot be
selected by route evaluation. OpenRouter requests use a single-provider
allowlist and disable provider fallback. Both adapters are non-streaming with
no application retry/fallback. Only normalized allowlisted execution evidence
leaves the adapter; supplier-reported monetary cost is not added to the
supplier-neutral outcome or Jous economics.

Use only hash-checked packaged assets under `model_assets/qwen3_32b`.
`Tokenizer.from_pretrained` and runtime Hub downloads are prohibited. The local
count is `LOCAL_PROVISIONAL`; it does not establish hosted-template equivalence.

Package/dependency and build evidence live in `docs/DEPENDENCIES.md` and
`docs/build-journey/V1.2-task-context-execution.md` at the repository root.
