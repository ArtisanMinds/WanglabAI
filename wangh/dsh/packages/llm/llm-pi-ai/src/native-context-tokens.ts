/** Codex model-visible byte accounting, localized for retained Responses windows. */

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function textBytes(value: unknown): number {
  return typeof value === 'string' ? Buffer.byteLength(value, 'utf8') : 0
}

function jsonBytes(value: unknown): number {
  return value === undefined ? 0 : Buffer.byteLength(JSON.stringify(value), 'utf8')
}

function contentBytes(value: unknown): number {
  if (typeof value === 'string') return textBytes(value)
  if (!Array.isArray(value)) return jsonBytes(value)
  return value.reduce((total: number, part: unknown) => {
    if (!record(part)) return total + jsonBytes(part)
    switch (part.type) {
      case 'input_text':
      case 'output_text': return total + textBytes(part.text)
      case 'refusal': return total + textBytes(part.refusal)
      case 'encrypted_content': return total + Math.ceil(textBytes(part.encrypted_content) * 9 / 16)
      // Retain the structural estimate for multimodal and unknown content;
      // image processing and provider-specific image pricing are unchanged.
      default: return total + jsonBytes(part)
    }
  }, 0)
}

function itemBytes(item: Record<string, unknown>): number {
  switch (item.type) {
    case 'compaction':
    case 'compaction_summary':
    case 'context_compaction':
      // Codex protocol::estimate_compaction_content_length normalizes replay
      // caches and encryption/base64 growth before the four-byte heuristic.
      return Math.ceil(textBytes(item.encrypted_content) / 3)
    case 'message': return contentBytes(item.content)
    case 'agent_message': return textBytes(item.author) + textBytes(item.recipient) + contentBytes(item.content)
    case 'reasoning':
      // Codex context_manager/history.rs excludes plaintext reasoning and
      // removes the encrypted reasoning envelope's fixed overhead.
      return Math.max(0, Math.floor(textBytes(item.encrypted_content) * 3 / 4) - 650)
    case 'function_call':
    case 'custom_tool_call':
      return textBytes(item.name) + textBytes(item.namespace ?? 'functions')
        + textBytes(item.type === 'function_call' ? item.arguments : item.input)
    case 'function_call_output':
    case 'custom_tool_call_output':
      return textBytes(item.call_id) + textBytes(item.name)
        + (item.type === 'function_call_output' ? textBytes(item.namespace) : 0) + contentBytes(item.output)
    case 'additional_tools':
    case 'tool_search_output': return jsonBytes(item.tools)
    case 'tool_search_call': return jsonBytes(item.arguments)
    case 'local_shell_call':
    case 'web_search_call': return jsonBytes(item.action)
    case 'configuration_update':
    case 'compaction_trigger': return 0
    // Compatible gateways may introduce items outside Codex's typed union.
    // Price their complete JSON rather than silently dropping their cost.
    default: return jsonBytes(item)
  }
}

/**
 * Estimate a retained native window independently of billed output tokens.
 * Uses Codex's per-item UTF-8 byte heuristic, including threefold compaction
 * payload normalization. This is approximate and can underprice legacy
 * checkpoints without replay caches; it is not a transport-size limit.
 * @param output - unchanged items from the latest checkpoint onward.
 * @returns estimated context tokens, excluding outer JSON and known metadata.
 */
export function estimateNativeContextTokens(output: readonly Record<string, unknown>[]): number {
  return output.reduce((tokens, item) => tokens + Math.ceil(itemBytes(item) / 4), 0)
}
