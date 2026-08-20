import { createHash } from 'node:crypto';
import z from '@deepseek-ai/schemastery';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import { launchEnvironmentOf } from '@deepseek-ai/dsh-launch-environment';
import { installSettingsSection, settingsNamespace } from '@deepseek-ai/dsh-settings';
import {
	DeepSeekSearchProvider,
	DEEPSEEK_DEFAULT_API_VERSION,
	DEEPSEEK_DEFAULT_MAX_TOKENS,
	DEEPSEEK_DEFAULT_MAX_USES,
	DEEPSEEK_DEFAULT_MODEL
} from '@deepseek-ai/dsh-web-search-deepseek';

export const name = 'wanglab-web-search-deepseek';
export const inject = ['web'];

const DEFAULT_API_KEY_ENV = 'DEEPSEEK_API_KEY';
const SEARCH_BASE_URL_ENV = 'DEEPSEEK_SEARCH_BASE_URL';
const WANGLAB_PROVIDER_PREFIX = 'wanglab-run-';

export const Config = z.object({
	apiKey: z.string().role('secret'),
	apiKeyEnv: z.string().role('credential-ref').default(DEFAULT_API_KEY_ENV),
	baseURL: z.string(),
	model: z.string().default(DEEPSEEK_DEFAULT_MODEL),
	apiVersion: z.string().default(DEEPSEEK_DEFAULT_API_VERSION),
	maxTokens: z.number().step(1).min(1).default(DEEPSEEK_DEFAULT_MAX_TOKENS),
	maxUses: z.number().step(1).min(1).default(DEEPSEEK_DEFAULT_MAX_USES)
});

export const WEB_SEARCH_DEEPSEEK_SETTINGS_NAMESPACE =
	settingsNamespace('web-search-deepseek');

function initiatingRunId(ctx) {
	const initiator = ctx.get('agents')?.currentInitiator();
	const provider =
		initiator?.session.requestContext()?.provider ?? initiator?.options?.provider;
	if (typeof provider !== 'string' || !provider.startsWith(WANGLAB_PROVIDER_PREFIX)) {
		return undefined;
	}
	const runId = provider.slice(WANGLAB_PROVIDER_PREFIX.length);
	return runId.length > 0 ? runId : undefined;
}

function runSearchCredentialRef(runId) {
	const digest = createHash('sha256').update(runId, 'utf8').digest('hex');
	return `WANGLAB_SEARCH_${digest.slice(0, 24).toUpperCase()}`;
}

function relayBaseURL(ctx, config, runId) {
	const baseURL =
		config.baseURL ?? launchEnvironmentOf(ctx).get(SEARCH_BASE_URL_ENV)?.value;
	if (typeof baseURL !== 'string' || baseURL.length === 0 || runId === undefined) {
		return 'not-a-url';
	}
	return `${baseURL.replace(/\/$/, '')}/runs/${encodeURIComponent(runId)}`;
}

function resolveOptions(ctx, config) {
	const runId = initiatingRunId(ctx);
	const apiKeyEnv = credentialRef(
		runId === undefined
			? config.apiKeyEnv ?? DEFAULT_API_KEY_ENV
			: runSearchCredentialRef(runId)
	);
	const literalApiKey =
		runId === undefined && typeof config.apiKey === 'string' && config.apiKey.length > 0
			? config.apiKey
			: undefined;
	return {
		...(literalApiKey === undefined ? {} : { apiKey: literalApiKey }),
		resolveApiKey: async () => {
			const credentials = ctx.get('credentials');
			if (credentials !== undefined) {
				return (await credentials.resolve(apiKeyEnv))?.value;
			}
			return launchEnvironmentOf(ctx).get(apiKeyEnv)?.value;
		},
		apiKeyEnv,
		baseURL: relayBaseURL(ctx, config, runId),
		model: config.model ?? DEEPSEEK_DEFAULT_MODEL,
		apiVersion: config.apiVersion ?? DEEPSEEK_DEFAULT_API_VERSION,
		maxTokens: config.maxTokens ?? DEEPSEEK_DEFAULT_MAX_TOKENS,
		maxUses: config.maxUses ?? DEEPSEEK_DEFAULT_MAX_USES,
		recordRequest: (request) => {
			ctx.get('agents')?.currentInitiator()?.session.append(
				'web/deepseek-search-llm-request',
				request
			);
		}
	};
}

export function apply(ctx, config) {
	let current = () => config;
	installSettingsSection(
		ctx,
		WEB_SEARCH_DEEPSEEK_SETTINGS_NAMESPACE,
		Config,
		config,
		{
			setSource: (source) => {
				current = source;
			},
			onChange: () => {}
		}
	);
	ctx.web.registerSearchProvider(
		new DeepSeekSearchProvider(() => resolveOptions(ctx, current()))
	);
}
