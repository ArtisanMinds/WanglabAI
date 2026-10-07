/** Optional image generation over the existing authenticated WangH tool executor. */
import type { ToolDefinition, ToolRunContext } from '@deepseek-ai/dsh-tools'
import type { SessionToolDefinition } from './types.ts'
import { wanghToolDefinition } from './wangh-tools.ts'

const description = `Generate or edit a raster image when the user asks for one. Describe the subject, composition, style, exact text, and constraints without inventing requirements. For a new image omit reference_image_ids. For edits pass the file IDs of the intended references, describe the changes, and preserve unaffected details. Use file IDs from attachments or returned image links; never invent IDs. Use deterministic code for charts and SVG assets when appropriate. The tool returns the finished image and a download link: reproduce both in your reply using the returned Markdown, never return only a link or base64. A clear image request does not need a second confirmation.`

/**
 * Build a catalog entry whose execution credential follows the active run.
 * @param executor - resolves and authorizes the current Session's run credential.
 * @returns a scoped tool using WangH's shared HTTP bridge.
 */
export function imageGenerationTool(executor: (exec: ToolRunContext) => NonNullable<SessionToolDefinition['executor']>): ToolDefinition {
  const spec: SessionToolDefinition = {
    name: 'generate_image', description,
    parameters: {
      type: 'object', additionalProperties: false, required: ['prompt'],
      properties: {
        prompt: { type: 'string', description: 'Image generation or editing instructions.' },
        reference_image_ids: {
          type: 'array', items: { type: 'string' },
          description: 'Optional file IDs of user-provided or previously generated reference images.',
        },
      },
    },
  }
  return {
    ...wanghToolDefinition(spec),
    output: {
      schema: {},
      render: (_args, value) => [{ type: 'text', text:
        value !== null && typeof value === 'object' && !Array.isArray(value) && typeof value.content === 'string'
          ? value.content : JSON.stringify(value) }],
    },
    execute: (args, exec) => wanghToolDefinition({ ...spec, executor: executor(exec) }).execute(args, exec),
  }
}
