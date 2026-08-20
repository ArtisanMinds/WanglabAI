import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vitest/config';

export default defineConfig({
	plugins: [sveltekit()],
	define: {
		APP_VERSION: JSON.stringify(process.env.npm_package_version || 'test'),
		APP_BUILD_HASH: JSON.stringify(process.env.APP_BUILD_HASH || 'test-build')
	},
	test: {
		passWithNoTests: true,
		include: ['src/**/*.test.{js,ts}', 'src/**/*.spec.{js,ts}'],
		exclude: [
			'**/node_modules/**',
			'**/.svelte-kit/**',
			'**/.candidate-data/**',
			'**/wangh/**',
			'**/backend/**'
		]
	},
	server: {
		watch: {
			ignored: [
				'**/.candidate-data/**',
				'**/wangh/dsh/**',
				'**/wangh/open-terminal/**',
				'**/wangh/terminals/**'
			]
		}
	}
});
