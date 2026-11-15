/** Disjoint token buckets from settled New API requests. */
export interface BilledTurnUsage {
  readonly uncachedInputTokens: number
  readonly cacheReadTokens: number
  readonly cacheWriteTokens: number
  readonly outputTokens: number
  /** Provider-reported subset of output, omitted without complete receipt detail. */
  readonly reasoningTokens?: number
  /** Display total; never used to estimate a charge. */
  readonly totalTokens: number
}

/** Generation controls captured at admission, independent of today's selection. */
export interface TurnGenerationOptions {
  readonly model: string
  readonly reasoningEffort?: string
  readonly imageGeneration?: { readonly resolution: '1K' | '2K' | '4K'; readonly aspectRatio: string }
}

/** Settled, deduplicated retrieval receipts; their cost is already in the conversation total. */
export interface BilledToolUsage {
  readonly successfulRequests: number
  readonly totalCost: string
}

/** Independently charged retrieval operations, omitted until authoritative receipts exist. */
export type BillingToolUsage = Readonly<Partial<Record<'deepseek-search' | 'deepseek-fetch' | 'web_search' | 'web_fetch' | 'web_research', BilledToolUsage>>>

/** Authoritative WangH billing summary derived from New API receipts. */
export type BillingSummary =
  | { readonly state: 'empty' }
  | {
    readonly state: 'pending'
    readonly turn: number
    readonly active: boolean
    readonly turnCost: string
    readonly turnCosts: Readonly<Record<string, string>>
    /** Omitted turns retain native usage until complete receipts are available. */
    readonly turnUsages?: Readonly<Record<string, BilledTurnUsage>>
    readonly turnOptions?: Readonly<Record<string, TurnGenerationOptions>>
    readonly conversationCost: string
    /** Settled conversation receipts grouped by charged model, including replaced runs. */
    readonly modelCosts?: Readonly<Record<string, string>>
    readonly toolUsage?: BillingToolUsage
    readonly turnToolUsage?: Readonly<Record<string, BillingToolUsage>>
    /** Same chat/user receipts as the cost, including replaced runs and metadata. Pending requests are excluded. */
    readonly conversationUsage?: BilledTurnUsage
    readonly currency: 'CNY'
  }
  | {
    readonly state: 'settled'
    readonly turn: number
    readonly turnCost: string
    readonly turnCosts: Readonly<Record<string, string>>
    readonly turnUsages?: Readonly<Record<string, BilledTurnUsage>>
    readonly turnOptions?: Readonly<Record<string, TurnGenerationOptions>>
    readonly conversationCost: string
    readonly modelCosts?: Readonly<Record<string, string>>
    readonly toolUsage?: BillingToolUsage
    readonly turnToolUsage?: Readonly<Record<string, BillingToolUsage>>
    readonly conversationUsage?: BilledTurnUsage
    readonly currency: 'CNY'
  }
