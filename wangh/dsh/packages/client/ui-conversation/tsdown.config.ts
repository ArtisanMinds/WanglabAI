import { clientBundle } from '../tsdown.client.ts'

const bundle = clientBundle('@deepseek-ai/dsh-client-ui-conversation', ['lib/types/index.js', 'lib/types/invariant.js'])

export default (options: Parameters<typeof bundle>[0]) => bundle(options).map(config =>
  config.name === '@deepseek-ai/dsh-client-ui-conversation/client'
    ? { ...config, minify: process.env.NODE_ENV !== 'development' }
    : config)
