/** Image results over the existing authenticated WangH tool executor. */
import type { Context } from '@deepseek-ai/cordis'
import { AttachmentError, AttachmentId } from '@deepseek-ai/dsh-attachment'
import type { ImageAttachmentRef, ImageMediaType } from '@deepseek-ai/dsh-attachment'
import type { ContentBlock } from '@deepseek-ai/dsh-llm'
import type { ToolDefinition, ToolRunContext } from '@deepseek-ai/dsh-tools'
import type { JsonValue } from '@deepseek-ai/dsh-util-values'
import type { SessionToolDefinition } from './types.ts'
import { wanghToolDefinition } from './wangh-tools.ts'

/** Bundled WangH skill that is available exactly while `generate_image` is enabled. */
export const IMAGE_GENERATION_SKILL = 'image-generation'

/** Fixed aspect-ratio presets accepted by the WangH image executor. */
export const IMAGE_ASPECT_RATIOS = ['auto', '1:1', '3:2', '2:3', '4:3', '3:4', '16:9', '9:16'] as const

const description = `Generate or edit a raster image when the user asks for one. Load the \`${IMAGE_GENERATION_SKILL}\` skill before the first image of a conversation when it is listed. Keep every detail the user gave; for a vague request add only medium, composition, lighting and palette, and never add text, logos or objects that were not requested. Quote text that must appear in the image exactly. For a new image omit reference_image_ids. For edits pass the file IDs of the intended references, state what changes, and restate what must stay the same. Use file IDs from attachments or earlier results; never invent IDs. Choose aspect_ratio from the destination. The image model and resolution follow the user's settings and cannot be chosen here; do not describe model settings or output dimensions unless asked. When the user asks for another model or resolution, tell them they can change it in 设置 → 模型. When the result includes the image, check it once for garbled text, a missing requested element, the wrong aspect ratio or a watermark, and report any defect without automatically generating another billed image. Then reproduce the returned Markdown image and download link in your reply; never return only a link or base64. A clear image request does not need a second confirmation. Use deterministic code for charts, diagrams and SVG assets.`

const MEDIA_TYPES: readonly ImageMediaType[] = ['image/png', 'image/jpeg', 'image/webp', 'image/gif']

/** One generated image stored for the model, keyed by its WangH file ID. */
interface GeneratedImageAttachment {
  fileId: string
  attachmentId: string
  mediaType: ImageMediaType
  bytes: number
  width: number
  height: number
  originalDimensions?: { width: number; height: number }
}

function record(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : undefined
}

function attachmentsOf(value: unknown): GeneratedImageAttachment[] {
  const list = record(value)?.attachments
  return Array.isArray(list) ? list as GeneratedImageAttachment[] : []
}

function imageRef(image: GeneratedImageAttachment): ImageAttachmentRef {
  return {
    attachmentId: AttachmentId(image.attachmentId), mediaType: image.mediaType,
    bytes: image.bytes, width: image.width, height: image.height,
    ...image.originalDimensions === undefined ? {} : { originalDimensions: { ...image.originalDimensions } },
  }
}

/**
 * Project an image result into the Markdown shown to the user and the images shown to the model.
 * @param value - executor result recorded for the call.
 * @param generated - use generation Markdown, or retain the full file/paper result.
 * @returns the Markdown text block, one file-ID line and image block per stored image.
 */
export function imageToolContent(value: unknown, generated = true): ContentBlock[] {
  const content = record(value)?.content
  const blocks: ContentBlock[] = [{ type: 'text', text: generated && typeof content === 'string' ? content
    : typeof value === 'string' ? value : JSON.stringify(value) }]
  for (const image of attachmentsOf(value)) {
    blocks.push(
      { type: 'text', text: `${generated ? 'Generated image file ID' : 'Image'}: ${image.fileId}` },
      { type: 'image', attachment: imageRef(image) },
    )
  }
  return blocks
}

/** Whether the calling route declares image input; an unresolved route receives Markdown only. */
async function routeReadsImages(ctx: Context, exec: ToolRunContext): Promise<boolean> {
  const selection = exec.agent?.model.current()
  const provider = selection?.provider
  const model = selection?.model
  const llm = ctx.get('llm')
  if (provider === undefined || model === undefined || llm === undefined) return false
  let info: Awaited<ReturnType<typeof llm.resolveModelInfo>>
  try {
    info = await llm.resolveModelInfo(provider, model, exec.signal)
  } catch (error: unknown) {
    // An unresolvable route only loses the model copy; the user still receives the image.
    void error
    return false
  }
  return info.inputModalities?.includes('image') === true
}

/**
 * Store returned image bytes as session attachments and drop the bytes from the recorded result.
 * Each image passes the deployment's attachment limits; the model request applies the
 * account's image-compression budget to these attachments like any other image.
 * @param ctx - context supplying attachment storage and model capabilities.
 * @param exec - current tool execution and model route.
 * @param result - authenticated executor result, optionally including image_data.
 * @param required - reject an image read when its pixels cannot reach the model.
 * @returns result with persisted attachment references instead of image bytes.
 */
export async function withModelImages(ctx: Context, exec: ToolRunContext, result: JsonValue, required = false): Promise<JsonValue> {
  const value = record(result)
  if (value === undefined || !('image_data' in value)) return result
  const { image_data: imageData, ...recorded } = value
  const attachments = ctx.get('attachments')
  if (attachments === undefined || !Array.isArray(imageData) || !await routeReadsImages(ctx, exec)) {
    if (required) throw new Error('The selected model cannot view this image. Choose a model with image input.')
    return recorded as JsonValue
  }
  const stored: GeneratedImageAttachment[] = []
  for (const item of imageData) {
    const image = record(item)
    const mediaType = MEDIA_TYPES.find(type => type === image?.media_type)
    if (image === undefined || mediaType === undefined || typeof image.id !== 'string' || typeof image.data !== 'string') continue
    let ref: ImageAttachmentRef
    try {
      ref = await attachments.saveImage({ data: Buffer.from(image.data, 'base64'), mediaType, name: `${image.id}.${mediaType.slice(6)}` })
    } catch (error: unknown) {
      // A refused model copy leaves the image visible to the user through its Markdown link.
      if (error instanceof AttachmentError && !required) continue
      throw error
    }
    stored.push({
      fileId: image.id, attachmentId: ref.attachmentId, mediaType: ref.mediaType,
      bytes: ref.bytes, width: ref.width, height: ref.height,
      ...ref.originalDimensions === undefined ? {} : { originalDimensions: { ...ref.originalDimensions } },
    })
  }
  return (stored.length === 0 ? recorded : { ...recorded, attachments: stored }) as JsonValue
}

/**
 * Build a catalog entry whose execution credential follows the active run.
 * @param ctx - Agent context supplying the optional `attachments` and `llm` services.
 * @param executor - resolves and authorizes the current Session's run credential.
 * @returns a scoped tool using WangH's shared HTTP bridge.
 */
export function imageGenerationTool(ctx: Context, executor: (exec: ToolRunContext) => NonNullable<SessionToolDefinition['executor']>): ToolDefinition {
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
        aspect_ratio: {
          type: 'string', enum: [...IMAGE_ASPECT_RATIOS],
          description: 'Output aspect ratio. auto follows the last reference image, or makes a square without references.',
        },
      },
    },
  }
  return {
    ...wanghToolDefinition(spec),
    output: { schema: {}, render: (_args, value) => imageToolContent(value) },
    // The credential check stays synchronous so a disabled tool refuses before any request.
    execute: (args, exec) => {
      const definition = wanghToolDefinition({ ...spec, executor: executor(exec) })
      return Promise.resolve(definition.execute(args, exec)).then(result => withModelImages(ctx, exec, result as JsonValue))
    },
  }
}
