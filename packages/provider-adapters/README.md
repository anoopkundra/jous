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
allowlist and disable provider fallback. All adapters are non-streaming with
no application retry/fallback. Only normalized allowlisted execution evidence
leaves the adapter; supplier-reported monetary cost is not added to the
supplier-neutral outcome or Jous economics.

The Vercel AI Gateway adapter is registered through the same adapter and
credential registries, using a DeepSeek V4.1 Flash / DeepSeek provider fixture
that is also deliberately absent from the production route catalog. Its
OpenAI-compatible Chat Completions request sends
`providerOptions.gateway.only` with exactly one provider slug; it does not use
provider ordering, Vercel Auto, or model fallbacks. The fixture is transport
coverage only and has no approved pricing or funding authority, so it is not
admission-ready or executable through normal product selection. The completion
ID is preserved as the Vercel generation correlation ID for future operator
reconciliation. The documented normal response does not expose final provider
identity, so it remains unavailable in the normalized outcome; a later
generation lookup can supply provider and cost evidence. Lookup and monetary
cost are not part of normal execution or Jous economic authority.

DeepInfra Direct has a separate closed Qwen3-32B Native raw-prompt fixture.
Its adapter sends the deterministic local rendering as Native `input`; the
Native API does not apply a chat template. The fixture is not in the production
route catalog. Local rendering/counting remains provisional because the
DeepInfra serving tokenizer identity is not confirmed, so pre-dispatch token
authority is conditional and normal route selection remains fail-closed.

Use only hash-checked packaged assets under `model_assets/qwen3_32b`.
`Tokenizer.from_pretrained` and runtime Hub downloads are prohibited. The local
count is `LOCAL_PROVISIONAL`; it does not establish hosted-template equivalence.

DeepInfra Direct has a separate closed Qwen3-32B Native raw-prompt fixture.
Its adapter sends the deterministic local rendering as Native `input`; the
Native API does not apply a chat template. The fixture is not in the production
route catalog. Local rendering/counting remains provisional because the
DeepInfra serving tokenizer identity is not confirmed, so pre-dispatch token
authority is conditional and normal route selection remains fail-closed.

Package/dependency and build evidence live in `docs/DEPENDENCIES.md` and
`docs/build-journey/V1.2-task-context-execution.md` at the repository root.
