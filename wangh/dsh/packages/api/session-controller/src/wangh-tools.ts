/** Server-owned function-tool capabilities; browser calls cannot choose executor credentials. */
import { assertSupportedJsonSchema, type ToolDefinition } from '@deepseek-ai/dsh-tools'
import { isJsonValue, type JsonValue } from '@deepseek-ai/dsh-util-values'
import type { SessionToolDefinition } from './types.ts'
import type { Context } from '@deepseek-ai/cordis'
import { imageToolContent, withModelImages } from './image-tool.ts'

function allowedWanghToolEndpoint(endpoint: URL): boolean {
  // The executor is an internal WangH capability, never an arbitrary URL
  // supplied by a browser. Keep the check at the DSH boundary as a second
  // line of defence even though WangH currently generates the capability.
  if (
    !['http:', 'https:'].includes(endpoint.protocol) ||
    endpoint.pathname !== '/internal/v1/tools/execute' ||
    endpoint.search ||
    endpoint.hash ||
    endpoint.username ||
    endpoint.password
  )
    return false
  const configuredOrigins = [process.env.WANGLAB_TOOL_EXECUTOR_URL, process.env.AGENT_HARNESS_GATEWAY_URL].flatMap(
    (value) => {
      if (!value) return []
      try {
        return [new URL(value).origin]
      } catch {
        return []
      }
    },
  )
  if (configuredOrigins.length > 0) return configuredOrigins.includes(endpoint.origin)
  return endpoint.protocol === 'http:' && ['localhost', '127.0.0.1', 'webui', 'open-webui'].includes(endpoint.hostname)
}

export function wanghToolDefinition(tool: SessionToolDefinition, imageContext?: Context): ToolDefinition {
  // Validate the untrusted WangH/API schema before it enters DSH's scoped
  // registry. Registration validates the output schema, but parameters are a
  // model-facing projection and otherwise could carry unsupported keywords or
  // non-lossless values into a later assembly.
  assertSupportedJsonSchema(tool.parameters)
  const executor = tool.executor
  return {
    name: tool.name,
    description: tool.description,
    parameters: tool.parameters,
    output: {
      // WangH tool results are opaque JSON; an unconstrained schema is the
      // supported DSH representation for that contract.
      schema: {},
      render: (_args, value) => imageContext === undefined ? [
        {
          type: 'text',
          text: typeof value === 'string' ? value : JSON.stringify(value),
        },
      ] : imageToolContent(value, false),
    },
    async execute(args, exec) {
      if (executor === undefined) {
        // Caller-owned function tools are a deliberate one-step boundary:
        // DSH records the call and ends this turn, while the API projection
        // returns the call to the caller for execution.
        exec.concludeTurn()
        return args
      }
      const base =
        executor.endpoint ??
        process.env.WANGLAB_TOOL_EXECUTOR_URL ??
        `${process.env.AGENT_HARNESS_GATEWAY_URL ?? 'http://webui:8080'}/internal/v1/tools/execute`
      let endpoint: URL
      try {
        endpoint = new URL(base)
      } catch (error) {
        throw new Error(`invalid WangH tool executor endpoint: ${String(error)}`)
      }
      if (!allowedWanghToolEndpoint(endpoint)) {
        throw new Error('WangH tool executor endpoint is not an allowed internal route')
      }
      const response = await fetch(endpoint, {
        method: 'POST',
        headers: {
          authorization: `Bearer ${executor.token}`,
          'content-type': 'application/json',
          'x-wangh-tool-name': tool.name,
        },
        body: JSON.stringify({
          run_id: executor.runId,
          tool_id: executor.toolId,
          name: tool.name,
          call_id: exec.callId,
          arguments: args,
        }),
        signal: exec.signal,
      })
      let payload: unknown
      try {
        payload = await response.json()
      } catch {
        payload = undefined
      }
      if (!response.ok) {
        const rawDetail =
          payload && typeof payload === 'object' && 'detail' in payload
            ? (payload as { detail?: unknown }).detail
            : undefined
        const detail = typeof rawDetail === 'string' && rawDetail !== '' ? rawDetail : `HTTP ${response.status}`
        throw new Error(`WangH tool ${tool.name} failed: ${detail}`)
      }
      if (!payload || typeof payload !== 'object' || (payload as { ok?: unknown }).ok !== true) {
        throw new Error(`WangH tool ${tool.name} returned an invalid result`)
      }
      const result = (payload as { result?: unknown }).result
      if (!isJsonValue(result)) {
        throw new Error(`WangH tool ${tool.name} returned a non-JSON result`)
      }
      return imageContext === undefined ? result : withModelImages(imageContext, exec, result as JsonValue, true)
    },
  }
}

const SESSION_TOOL_NAME_PATTERN = /^[A-Za-z0-9_-]+$/

export function validateSessionToolWireDefinition(tool: SessionToolDefinition): void {
  if (tool.name.length > 64 || !SESSION_TOOL_NAME_PATTERN.test(tool.name)) {
    throw new TypeError(`invalid session tool name "${tool.name}"`)
  }
  if (!isJsonValue(tool.parameters)) {
    throw new TypeError(`session tool "${tool.name}" parameters must be lossless JSON`)
  }
  if (tool.executor !== undefined && (!tool.executor.toolId || tool.executor.toolId.length > 200)) {
    throw new TypeError(`WangH tool "${tool.name}" is missing a bounded tool id`)
  }
}
