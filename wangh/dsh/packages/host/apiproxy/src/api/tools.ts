/** Session-scoped catalog and selection of DSH's installed native tools. */

import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { RpcRequest, RpcResponse } from './rpc.ts'

/** One native tool the session may expose to its model. */
export interface ToolEntry {
  readonly name: string
  readonly description: string
  readonly enabled: boolean
  /** Built into the selected mode; cannot be disabled through Extensions. */
  readonly required?: boolean
}

/** RPC surface for listing and replacing a session's native-tool selection. */
export interface ToolsApi {
  /** List every configurable native tool and its current session selection. */
  list(request: RpcRequest<{ sessionId: SessionId }>): Promise<RpcResponse<{ tools: readonly ToolEntry[] }>>

  /** Replace the enabled native-tool names for one idle session. */
  select(request: RpcRequest<{ sessionId: SessionId; tools: readonly string[] }>):
  Promise<RpcResponse<{ tools: readonly string[] }>>
}
