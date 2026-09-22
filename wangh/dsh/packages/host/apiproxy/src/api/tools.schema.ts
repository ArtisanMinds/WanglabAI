/** Wire schemas for the native tool catalog and session selection. */

import { z } from 'zod'
import type { RequestPayload, ResponseValue } from './rpc-map.ts'
import type { Wire } from './rpc.schema.ts'
import { sessionIdSchema } from './sessions.schema.ts'
import type { ToolEntry } from './tools.ts'

/** Wire schema for one configurable tool row. */
export const toolEntrySchema = z.object({
  name: z.string().min(1),
  description: z.string(),
  enabled: z.boolean(),
  required: z.boolean().optional(),
  group: z.enum(['subagents', 'workflow']).optional(),
}) satisfies z.ZodType<Wire<ToolEntry>>

/** Request schema for reading a session's tool catalog. */
export const toolListRequestSchema = z.object({
  sessionId: sessionIdSchema,
}) satisfies z.ZodType<Wire<RequestPayload<'tool.list'>>>

/** Response schema for a session's tool catalog. */
export const toolListValueSchema = z.object({
  tools: z.array(toolEntrySchema),
}) satisfies z.ZodType<Wire<ResponseValue<'tool.list'>>>

/** Request schema for replacing a session's enabled tool names. */
export const toolSelectRequestSchema = z.object({
  sessionId: sessionIdSchema,
  tools: z.array(z.string().min(1)).max(256),
  subagentsEnabled: z.boolean().optional(),
}) satisfies z.ZodType<Wire<RequestPayload<'tool.select'>>>

/** Response schema for the accepted enabled tool names. */
export const toolSelectValueSchema = z.object({
  tools: z.array(z.string().min(1)),
}) satisfies z.ZodType<Wire<ResponseValue<'tool.select'>>>
