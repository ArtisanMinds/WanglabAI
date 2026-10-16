import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';
import { buildBrowserCompat } from './scripts/build-browser-compat.mjs';

const buildHash = process.env.APP_BUILD_HASH || process.env.BUILD_HASH || 'dev-build';
const appVersion = process.env.npm_package_version;

export default defineConfig({
	plugins: [
		{
			name: 'browser-compatibility-loader',
			buildStart() {
				return buildBrowserCompat();
			}
		},
		sveltekit(),
		{
			name: 'webui-build-metadata',
			generateBundle() {
				this.emitFile({
					type: 'asset',
					fileName: 'webui-build.json',
					source: JSON.stringify({ version: appVersion, build_hash: buildHash })
				});
			}
		}
	],
	define: {
		APP_VERSION: JSON.stringify(appVersion),
		APP_BUILD_HASH: JSON.stringify(buildHash)
	},
	build: {
		sourcemap: false,
		chunkSizeWarningLimit: 20000,
		rollupOptions: {
			output: {
				compact: true
			},
			external: []
		}
	},
	worker: {
		format: 'es'
	},
	esbuild: {
		pure: process.env.ENV === 'dev' ? [] : ['console.log', 'console.debug', 'console.error'],
		treeShaking: true
	}
});
