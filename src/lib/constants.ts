import { browser, dev } from '$app/environment';
// import { version } from '../../package.json';

export const APP_NAME = 'WanglabAI';

export const WEBUI_HOSTNAME = browser ? (dev ? `${location.hostname}:8080` : ``) : '';
export const WEBUI_BASE_URL = browser ? (dev ? `http://${WEBUI_HOSTNAME}` : ``) : ``;
export const WEBUI_API_BASE_URL = `${WEBUI_BASE_URL}/api/v1`;

export const OPENAI_API_BASE_URL = `${WEBUI_BASE_URL}/openai`;

export const WEBUI_VERSION = APP_VERSION;
export const WEBUI_BUILD_HASH = APP_BUILD_HASH;

export const DEFAULT_CAPABILITIES = {
	text: true,
	vision: true,
	file_upload: true,
	web_fetch: true,
	is_image_model: false,
	citations: true,
	status_updates: true,
	usage: undefined
};

/** Legacy model fields removed from OpenWebUI model metadata.
 * DSH owns reasoning levels and validates them against its upstream catalog.
 */
export const LEGACY_REASONING_FIELDS = [
	'reasoning_effort',
	'reasoning_tags',
	'reasoningEfforts',
	'defaultEffort',
	'thinking_modes',
	'thinking_default',
	'thinkingBudgets'
] as const;

export const PASTED_TEXT_CHARACTER_LIMIT = 512;

// Source: https://kit.svelte.dev/docs/modules#$env-static-public
// This feature, akin to $env/static/private, exclusively incorporates environment variables
// that are prefixed with config.kit.env.publicPrefix (usually set to PUBLIC_).
// Consequently, these variables can be securely exposed to client-side code.
