# @deepseek-ai/dsh-client-ui-model-selection

English | [中文](README.zh.md)

Embedded model-selection messages identify their Session. The embedding accepts them only for its current Session outside navigation, preserving the active draft's model when an older directory finishes loading. The Host serializes blank-session creation and initial model selection before returning its model directory.

WangH's embedded directory uses administrator display groups, with unassigned models under `Default`. Group order, group icons, and model order are supplied by the host; group labels do not change provider routing. The selector loads one icon on each group heading and renders text-model rows by name. Models accepting image input show an inline image glyph. Explicit `isImageModel` rows use WangH's shared colorful painting mark and the same Harness composer and transcript through the host's native image adapter. Image runs disable tools in the backend and offer no reasoning levels; the composer remains mounted. The host applies model visibility and permissions to both kinds of choice. Model preferences open from the top-right header icon, with its label shown on hover or focus.

Model selection plugin, browser half: the composer's named `conversation.input.model` seat reads one per-session directory owned by `ModelDirectoryResolver` (`ctx.modelDirectories`). It loads the session's advisory directory through `session.models` and submits through `session.selectModel`. The compact composer trigger opens a two-level Model/Effort menu: models stay provider-grouped, while the selected exact model supplies its adapter-owned effort names, descriptions, and default. Model selection is intentionally absent from the Command menu because the composer owns that control.

A cold directory loads on mount so the trigger can resolve its model. An embedded WangH session with a matching cached model row renders its directory and model identity immediately, then refreshes from the Host to restore that user's latest reasoning preference. Creating a new chat does not wait on `session.models` before showing the selected model.

A mounted selector reloads when its resident directory resets to idle, so returning to a new chat resolves the default model without a pointer gesture. Transport failures settle as an error with retry available instead of leaving the directory loading.

The Host-reported provider/model/reasoning `ModelSelection` is the single selection fact, but it is echoed only when the exact provider/model pair remains in the advertised groups; an absent catalog row leaves the routable selection intact while the trigger prompts `Select model`, no stale row is synthesized, and no Effort row is shown until the user picks an advertised model. Directory loads and selections share a generation counter so an older response never overwrites a newer one; a connection reset drops every resident projection and repulls the Host-restored selection before display. Provider-local metadata failures list inline while usable groups stay selectable, and selection failures retain the prior selection and directory.

When the Host reports that no adapter serves the session's route (`session.models.routable`), this plugin raises a composer block through `ctx.conversation.blocks` and the input goes inert with this plugin's own copy; recovering clears it without a reload. It follows `routable` and nothing else: a `null` — before the first load, or after one failed — never blocks, or a slow Host would lock a working composer, and catalog membership never blocks either, because a route serving a model it stopped advertising is missing from the groups yet perfectly usable. The trigger's own `Select model` fallback still covers that case, which is display, not a gate.

Directories are per-session, resolved lazily through `ctx.modelDirectories.directoryFor(sessionId, context)`, and disposed with the supplied session context. Session contributions pass their binding context directly, including during initial construction. Addressed subagent sessions do not expose the selector, and their directory rejects loads, selections, and reconnect refreshes, because ordinary Agent-bound model RPCs would activate persisted child history outside the direct-parent continuation path.

Every resident directory refetches directly on forwarded `llm/adapters-updated` and `settings/document-updated` owner events. Provider topology, provider catalogs, and the default selection therefore converge without the Host or client runtime deriving a separate model-change alias.

The `/client` exports are the plugin body (`apply`/`inject`), `ModelDirectoryResolver`, `ModelDirectory` with its state fields, and the seat's injected face type.

## Model Experience

Indirectly, through the `session.selectModel` RPC available to ordinary sessions, the composer submits the complete `ModelSelection` that the Host snapshots at the next prompt-assembly boundary, so the following request uses the selected provider, model, and effort while a running step keeps its assembled selection; the selection becomes durable only when the existing request header records a request that consumes it, and menu interaction adds no prompt content.

#### KV Cache effect

Switching the route can reduce or invalidate provider-side cache reuse for subsequent requests; the prompt prefix itself is untouched.

## Known Limitations and Deferred Work

- **No create-time or addressed-subagent selection** — the selector requires an existing ordinary session's Agent; there is no draft-phase model choice to fold into session creation, and subagent continuation deliberately exposes no independent model-selection contract.
- **Directory names are presentation-only** — selection and persistence use provider/model/effort ids; a provider whose catalog or exact-model metadata lookup fails lists as an unselectable failure row until reload.
- **No arbitrary effort input** — the composer offers only the exact model's adapter-advertised levels; an adapter without reasoning metadata leaves the Effort row absent.
