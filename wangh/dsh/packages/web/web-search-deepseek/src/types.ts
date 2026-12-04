/**
 * Provider-private wire types for DeepSeek's Anthropic-compatible Messages API. A citeable
 * result item may carry its own excerpt; citation excerpts arrive in separate blocks, and the
 * provider joins them to items by URL. These types do not create a dependency on `ctx.llm`.
 * @module @deepseek-ai/dsh-web-search-deepseek/types
 */

/** A `web_search_result` item inside a `web_search_tool_result` block. */
export interface WebSearchResultItem {
  type: string
  url: string
  title?: string | null
  /** Provider-supplied page age/recency string (mapped to `publishedAt`). */
  page_age?: string | null
  /** Excerpt of the page, when the endpoint returns one with the item. */
  snippet?: string | null
}

/** A `web_search_tool_result` content block: the citeable result shape. */
export interface WebSearchToolResultBlock {
  type: 'web_search_tool_result'
  content?: WebSearchResultItem[]
}

/** One citation location inside a `text` block (the snippet source). */
export interface CitationLocation {
  type?: string
  url?: string | null
  cited_text?: string | null
}

/** A `text` content block: the model's prose plus per-URL citations. */
export interface TextBlock {
  type: 'text'
  text?: string | null
  citations?: CitationLocation[]
}

/** Any content block; only `web_search_tool_result` and `text` are consumed. */
export type ContentBlock = WebSearchToolResultBlock | TextBlock | { type: string }

/** DeepSeek's Anthropic Messages response envelope. */
export interface AnthropicResponse {
  content?: ContentBlock[]
}

/** DeepSeek's error response envelope (best-effort; fields vary). */
export interface AnthropicError {
  error?: { message?: string } | string
  message?: string
}

/** One source returned through the Responses search result JSON schema. */
export interface ResponsesSearchSource {
  url: string
  title?: string | null
  snippet?: string | null
  publishedAt?: string | null
}

/** JSON-schema result emitted only after the Responses model runs web search. */
export interface ResponsesSearchDocument {
  results: ResponsesSearchSource[]
}

/** One output item in an OpenAI Responses search call. */
export interface ResponsesOutputItem {
  type?: string
  status?: string
  role?: string
  text?: string | null
  arguments?: unknown
  output?: unknown
  action?: unknown
  results?: unknown
  content?: ResponsesOutputContent[]
}

/** A Responses message part, including provider URL-citation annotations. */
export interface ResponsesOutputContent {
  type?: string
  text?: string | null
  annotations?: ResponsesOutputAnnotation[]
  output_text?: string | null
  output?: unknown
  arguments?: unknown
}

/** A URL citation emitted by a Responses output-text part. */
export interface ResponsesOutputAnnotation {
  type?: string
  url?: string | null
  title?: string | null
  snippet?: string | null
  cited_text?: string | null
  start_index?: number | null
  end_index?: number | null
}

/** OpenAI Responses envelope consumed by the search provider. */
export interface ResponsesSearchResponse {
  status?: string
  error?: { message?: string } | string | null
  output_text?: string | null
  output?: ResponsesOutputItem[]
}
