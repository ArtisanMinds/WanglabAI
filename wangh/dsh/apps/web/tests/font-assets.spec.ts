import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { transform } from 'lightningcss'
import { build } from 'vite'
import { expect, it } from 'vitest'

it('loads emitted KaTeX fonts beside the stylesheet under an embedded host prefix', async () => {
  const require = createRequire(new URL('../../../packages/client/ui-primitives/package.json', import.meta.url))
  const result = await build({
    configFile: fileURLToPath(new URL('../vite.config.ts', import.meta.url)),
    logLevel: 'silent',
    build: {
      write: false,
      sourcemap: false,
      rollupOptions: {
        input: require.resolve('katex/dist/katex.min.css'),
      },
    },
  })
  if ('on' in result) throw new Error('Expected one finite build')
  const output = (Array.isArray(result) ? result : [result]).flatMap(bundle => bundle.output)
  const stylesheet = output.find(asset => asset.type === 'asset' && asset.fileName.endsWith('.css'))
  if (stylesheet?.type !== 'asset') throw new Error('KaTeX stylesheet missing')
  const css = transform({
    filename: stylesheet.fileName,
    code: Buffer.from(stylesheet.source),
    analyzeDependencies: true,
  })
  const fonts = css.dependencies?.filter(dependency => dependency.type === 'url' && !dependency.url.startsWith('data:')) ?? []
  expect(fonts.length).toBeGreaterThan(0)
  const prefix = '/api/v1/wanglab/dsh/'
  const stylesheetUrl = new URL(`${prefix}${stylesheet.fileName}`, 'https://seuai.chat')
  for (const font of fonts) {
    if (font.type !== 'url') continue
    expect(font.url.startsWith('/')).toBe(false)
    const pathname = new URL(font.url, stylesheetUrl).pathname
    expect(output.some(asset => pathname === `${prefix}${asset.fileName}`)).toBe(true)
  }
}, 15_000)
