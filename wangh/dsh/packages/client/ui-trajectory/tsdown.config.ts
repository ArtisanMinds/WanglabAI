import { clientBundle } from '../tsdown.client.ts'

const bundle = clientBundle('@deepseek-ai/dsh-client-ui-trajectory', ['lib/types/index.js'])

export default (options: Parameters<typeof bundle>[0]) => bundle(options).map(config =>
  config.name?.endsWith('/client') === true ? {
    ...config,
    inputOptions: {
      ...config.inputOptions,
      // Inline the shared string marker rather than emit a synchronous sibling chunk.
      optimization: { ...config.inputOptions?.optimization, inlineConst: true },
    },
  } : config,
)
