/** Disjoint token buckets from all settled New API requests in a visible turn. */
export interface BilledTurnUsage {
  readonly uncachedInputTokens: number
  readonly cacheReadTokens: number
  readonly cacheWriteTokens: number
  readonly outputTokens: number
  /** Display total; never used to estimate a charge. */
  readonly totalTokens: number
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
    readonly conversationCost: string
    readonly currency: 'CNY'
  }
  | {
    readonly state: 'settled'
    readonly turn: number
    readonly turnCost: string
    readonly turnCosts: Readonly<Record<string, string>>
    readonly turnUsages?: Readonly<Record<string, BilledTurnUsage>>
    readonly conversationCost: string
    readonly currency: 'CNY'
  }
