/** Disjoint token buckets from all settled New API requests in a visible turn. */
export interface BilledTurnUsage {
  readonly uncachedInputTokens: number
  readonly cacheReadTokens: number
  readonly cacheWriteTokens: number
  readonly outputTokens: number
  /** Display total; never used to estimate a charge. */
  readonly totalTokens: number
}

/** Generation controls captured at admission, independent of today's selection. */
export interface TurnGenerationOptions {
  readonly model: string
  readonly imageGeneration?: { readonly resolution: '1K' | '2K'; readonly aspectRatio: string }
}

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
    readonly currency: 'CNY'
  }
