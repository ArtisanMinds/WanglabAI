import { defineConfig } from 'cypress';

const allowedCandidatePorts = new Set(['9876', '9888', '9890', '9891', '9892', '9900']);
const expectedCandidatePort = process.env.CYPRESS_WANGH_E2E_PORT ?? '9876';
const candidateBaseUrl =
	process.env.CYPRESS_BASE_URL ?? `http://127.0.0.1:${expectedCandidatePort}`;

function assertCandidateUrl(baseUrl) {
	const parsed = new URL(baseUrl);
	if (
		!allowedCandidatePorts.has(expectedCandidatePort) ||
		parsed.protocol !== 'http:' ||
		parsed.hostname !== '127.0.0.1' ||
		parsed.port !== expectedCandidatePort
	) {
		throw new Error(`WangH browser E2E is candidate-only; refusing baseUrl ${baseUrl}`);
	}
}

assertCandidateUrl(candidateBaseUrl);

export default defineConfig({
	e2e: {
		baseUrl: candidateBaseUrl,
		supportFile: false,
		setupNodeEvents(on, config) {
			const baseUrl = String(config.baseUrl || '');
			assertCandidateUrl(baseUrl);
			return config;
		}
	},
	video: true
});
