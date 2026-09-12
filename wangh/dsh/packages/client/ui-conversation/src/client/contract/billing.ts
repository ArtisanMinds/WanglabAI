/** Authoritative WangH billing summary derived from New API receipts. */
export type BillingSummary =
  | { readonly state: 'empty' }
  | {
    readonly state: 'pending'
    readonly turn: number
    readonly active: boolean
    readonly turnCost: string
    readonly turnCosts: Readonly<Record<string, string>>
    readonly conversationCost: string
    readonly currency: 'CNY'
  }
  | {
    readonly state: 'settled'
    readonly turn: number
    readonly turnCost: string
    readonly turnCosts: Readonly<Record<string, string>>
    readonly conversationCost: string
    readonly currency: 'CNY'
  }
