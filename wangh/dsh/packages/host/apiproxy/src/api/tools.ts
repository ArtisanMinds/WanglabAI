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
  /** Independently selectable delegation capabilities; both require explicit consent. */
  readonly group?: 'subagents' | 'workflow'
}

/** RPC surface for listing and replacing a session's native-tool selection. */
export interface ToolsApi {
  /** List every configurable native tool and its current session selection. */
  list(request: RpcRequest<{ sessionId: SessionId }>): Promise<RpcResponse<{ tools: readonly ToolEntry[] }>>

  /** Replace idle-session tools; only an explicit subagentsEnabled flag grants delegation. */
  select(request: RpcRequest<{ sessionId: SessionId; tools: readonly string[]; subagentsEnabled?: boolean }>):
  Promise<RpcResponse<{ tools: readonly string[] }>>
}
