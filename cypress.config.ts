import { defineConfig } from 'cypress';

const candidateBaseUrl = process.env.CYPRESS_BASE_URL ?? 'http://127.0.0.1:9876';
const candidateUrl = new URL(candidateBaseUrl);
if (
	candidateUrl.protocol !== 'http:' ||
	candidateUrl.hostname !== '127.0.0.1' ||
	candidateUrl.port !== '9876'
) {
	throw new Error(`WangH browser E2E is candidate-only; refusing baseUrl ${candidateBaseUrl}`);
}

export default defineConfig({
	e2e: {
		baseUrl: candidateBaseUrl,
		supportFile: false,
		setupNodeEvents(on, config) {
			const baseUrl = String(config.baseUrl || '');
			const parsed = new URL(baseUrl);
			if (
				parsed.protocol !== 'http:' ||
				parsed.hostname !== '127.0.0.1' ||
				parsed.port !== '9876'
			) {
				throw new Error(`WangH browser E2E is candidate-only; refusing baseUrl ${baseUrl}`);
			}
			return config;
		}
	},
	video: true
});
