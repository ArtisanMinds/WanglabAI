/**
 * Browser-safe failure vocabulary and model catalog values of the configuration
 * surfaces this package serves. The redacted views live with their seam in
 * `@deepseek-ai/dsh-settings/types`, whose Cordis event declarations already
 * register that file for the Client compilation face.
 *
 * @module @deepseek-ai/dsh-api-settings-controller/types
 */

import type { LlmModelBadge } from '@deepseek-ai/dsh-llm/types'

declare module '@deepseek-ai/dsh-typert-protocol' {
  interface RemoteErrorDetailsMap {
    /**
     * Every seam refusal that is not a stale write: an unregistered or malformed
     * namespace, a read-only provider, schema validation, storage.
     */
    'settings/rejected': { readonly ns: string }
    /**
     * The stored revision moved after the caller read it. Its own outcome rather
     * than an invalid request: the caller must re-read and re-apply.
     */
    'settings/conflict': { readonly ns: string; readonly expected: number; readonly actual: number }
    /**
     * The provider refused a valid credential write, for example because the
     * stored document no longer parses. The details name only the reference,
     * never the value.
     */
    'credential/rejected': { readonly ref: string }
    /** Default-model initialization cannot inspect configured provider API keys. */
    'models/provider-credentials-unavailable': Record<string, never>
    /** The account provider lists no model to save as the default. */
    'models/provider-models-unavailable': { readonly provider: string }
  }
}

/** Confirmation that the settings document was handed to the native editor. */
export interface SettingsDocumentOpenValue {
  readonly opened: true
}

/** One adapter-owned reasoning effort for an exact model route. */
export interface ModelReasoningEffort {
  readonly id: string
  readonly name: string
  readonly description?: string
}

/** Selectable reasoning metadata for one exact model route. */
export interface ModelReasoning {
  readonly efforts: readonly ModelReasoningEffort[]
  readonly defaultEffort?: string
}

/** One model displayed inside its provider group. */
export interface ModelCatalogModel {
  /** Provider-authored label shown beside the name. */
  readonly badge?: LlmModelBadge
  /** Provider-owned model id. */
  id: string
  /** Provider-supplied display name. */
  name: string
  /** Host-owned initial web switches; explicit Session choices take precedence. */
  webToolDefaults?: { readonly search?: boolean; readonly fetch?: boolean }
  /** Optional provider-supplied description. */
  description?: string
  /** Same-origin avatar URL supplied by a host deployment, when available. */
  iconUrl?: string
  /** Provider or host-declared inputs, including video files on managed routes. */
  inputModalities?: readonly ('text' | 'image' | 'audio' | 'video')[]
  /** Host-configured outputs; absence means unknown, an empty list means none. */
  outputModalities?: readonly ('text' | 'image')[]
  /** Published base rates shared with the host's market; never used to settle usage. */
  price?: { mode: 'tokens'; input: number; output: number }
    | { mode: 'request'; request: number }
    | { mode: 'unavailable' }
  /** Explicit host-configured image-output model; never inferred from its name. */
  isImageModel?: boolean
  /** Native image choices advertised and enforced by the embedding host. */
  imageGeneration?: { resolutions: readonly ('1K' | '2K' | '4K')[]; aspectRatios: readonly string[] }
  /** Exact-route reasoning metadata when the adapter exposes it. */
  reasoning?: ModelReasoning
  /** Optional administrator tag used as the model's visible grouping label. */
  groupLabel?: string
  /** WangH's current user's last explicit effort for this model, when any. */
  preferredReasoningEffort?: string
}

/** One provider and its successfully loaded model catalog. */
export interface ModelProviderGroup {
  /** Provider route id used for requests. */
  id: string
  /** Provider display name. */
  name: string
  /** Optional provider mark for grouped selectors. */
  iconUrl?: string
  /** Administrator-facing model tag used as the visible group heading. */
  label?: string
  /** Models in provider-preferred order. */
  models: ModelCatalogModel[]
}

/** One provider whose model catalog lookup failed. */
export interface ModelCatalogFailure {
  readonly id: string
  readonly name: string
  readonly message: string
}

/** Exact model route saved as the deployment default. */
export interface ModelCatalogSelection {
  readonly provider: string
  readonly model: string
  readonly reasoningEffort?: string
  /** Native image choices, independent of reasoning. */
  readonly imageGeneration?: { resolution: '1K' | '2K' | '4K'; aspectRatio: string }
}

/** Host-generation model catalog and the default used by unconfigured Sessions. */
export interface ModelCatalog {
  readonly default: ModelCatalogSelection
  /** Account-owned presentation preferences supplied by the embedded host. */
  readonly pinnedModels?: readonly string[]
  readonly modelOrder?: readonly string[]
  /** Provider routes with at least one currently available catalog model. */
  readonly routableProviders: readonly string[]
  readonly groups: readonly ModelProviderGroup[]
  readonly failures: readonly ModelCatalogFailure[]
}
