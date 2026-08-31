import z from '@deepseek-ai/schemastery';
import { WebError } from '@deepseek-ai/dsh-web';
import { deadline, timeoutOf } from '@deepseek-ai/dsh-timeout';

export const name = 'wanglab-web-search-mcp';
export const inject = ['web'];

export const WANGLAB_MCP_SEARCH_PROVIDER_ID = 'wanglab-mcp';
export const WANGLAB_MCP_SEARCH_ENDPOINT = 'https://mcp.exa.ai/mcp';
export const WANGLAB_MCP_SEARCH_TIMEOUT_MS = 55000;

const DEFAULT_NUM_RESULTS = 8;
const DEFAULT_CONTEXT_CHARACTERS = 10000;
const DEFAULT_MAX_RESPONSE_BYTES = 256 * 1024;
const DEFAULT_MAX_ATTEMPTS = 3;
const DEFAULT_RETRY_BASE_DELAY_MS = 250;
const MAX_SNIPPET_CHARACTERS = 2400;
const SEARCH_TIMEOUT_CODE = 'WEB_SEARCH_TIMEOUT';

export const Config = z.object({
	endpoint: z.string().default(WANGLAB_MCP_SEARCH_ENDPOINT),
	numResults: z.number().step(1).min(1).max(20).default(DEFAULT_NUM_RESULTS),
	contextMaxCharacters: z.number().step(1).min(1000).max(50000).default(DEFAULT_CONTEXT_CHARACTERS),
	maxResponseBytes: z.number().step(1).min(1024).default(DEFAULT_MAX_RESPONSE_BYTES),
	maxAttempts: z.number().step(1).min(1).max(5).default(DEFAULT_MAX_ATTEMPTS),
	retryBaseDelayMs: z.number().step(1).min(0).max(5000).default(DEFAULT_RETRY_BASE_DELAY_MS),
	timeoutMs: z.number().step(1).min(1).default(WANGLAB_MCP_SEARCH_TIMEOUT_MS)
});

function isRecord(value) {
	return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function validHttpUrl(value) {
	try {
		const parsed = new URL(value);
		return parsed.protocol === 'http:' || parsed.protocol === 'https:';
	} catch {
		return false;
	}
}

function payloadsFromBody(body) {
	const trimmed = body.trim();
	const candidates = [];
	if (trimmed.startsWith('{')) candidates.push(trimmed);
	for (const line of body.split('\n')) {
		if (line.startsWith('data: ')) candidates.push(line.slice(6));
	}
	return candidates.flatMap((candidate) => {
		try {
			return [JSON.parse(candidate)];
		} catch {
			return [];
		}
	});
}

/** Extract the text content from one JSON-RPC or SSE MCP response. */
export function mcpSearchText(body) {
	for (const payload of payloadsFromBody(body)) {
		if (!isRecord(payload)) continue;
		if (isRecord(payload.error)) {
			throw new WebError(
				`MCP search error: ${String(payload.error.message ?? 'unknown provider error')}`,
				'WEB_PROVIDER_ERROR'
			);
		}
		const result = isRecord(payload.result) ? payload.result : undefined;
		if (!result || !Array.isArray(result.content)) continue;
		if (result.isError === true) {
			throw new WebError('MCP search provider rejected the query', 'WEB_PROVIDER_ERROR');
		}
		const text = result.content
			.filter((item) => isRecord(item) && item.type === 'text' && typeof item.text === 'string')
			.map((item) => item.text.trim())
			.filter(Boolean)
			.join('\n\n');
		if (text) return text;
	}
	throw new WebError('MCP search returned no text result', 'WEB_PROVIDER_ERROR');
}

/** Map Exa MCP's labelled result records into DSH's portable source records. */
export function parseMcpSearchSources(text) {
	const blocks = text.replaceAll('\r\n', '\n').split(/\n-{3,}\n/u);
	const sources = [];
	const seen = new Set();
	for (const block of blocks) {
		const lines = block.split('\n');
		const titleLine = lines.find((line) => line.startsWith('Title: '));
		const urlLine = lines.find((line) => line.startsWith('URL: '));
		const publishedLine = lines.find((line) => line.startsWith('Published: '));
		const highlightsAt = lines.findIndex((line) => line === 'Highlights:');
		const url = urlLine?.slice('URL: '.length).trim() ?? '';
		if (!validHttpUrl(url) || seen.has(url)) continue;
		const title = titleLine?.slice('Title: '.length).trim();
		const publishedAt = publishedLine?.slice('Published: '.length).trim();
		const snippet = highlightsAt >= 0
			? lines.slice(highlightsAt + 1).join('\n').trim().slice(0, MAX_SNIPPET_CHARACTERS)
			: '';
		sources.push({
			url,
			...(title ? { title } : {}),
			...(snippet ? { snippet } : {}),
			...(publishedAt && publishedAt !== 'N/A' ? { publishedAt } : {})
		});
		seen.add(url);
	}
	return sources;
}

async function boundedResponseText(response, maxBytes, signal) {
	if (!response.body) return '';
	const reader = response.body.getReader();
	const decoder = new TextDecoder();
	let total = 0;
	let text = '';
	while (true) {
		if (signal?.aborted) throw signal.reason ?? new DOMException('Search aborted', 'AbortError');
		const { done, value } = await reader.read();
		if (done) break;
		total += value.byteLength;
		if (total > maxBytes) {
			await reader.cancel();
			throw new WebError(
				`MCP search response exceeded ${maxBytes} bytes`,
				'WEB_PROVIDER_ERROR'
			);
		}
		text += decoder.decode(value, { stream: true });
	}
	return text + decoder.decode();
}

function searchFailure(error, signal, timeoutMs, phase) {
	const timeout = timeoutOf(signal, SEARCH_TIMEOUT_CODE);
	if (timeout !== undefined) {
		return new WebError(`MCP search timed out after ${timeoutMs}ms`, SEARCH_TIMEOUT_CODE, {
			cause: timeout
		});
	}
	if (signal.aborted) {
		return new WebError('MCP search aborted', 'WEB_ABORTED', { cause: error });
	}
	return new WebError(`MCP search ${phase} failed: ${String(error)}`, 'WEB_PROVIDER_ERROR', {
		cause: error
	});
}

function waitForRetry(delayMs, signal) {
	if (signal.aborted) return Promise.reject(signal.reason);
	return new Promise((resolve, reject) => {
		const timer = setTimeout(() => {
			signal.removeEventListener('abort', abort);
			resolve();
		}, delayMs);
		const abort = () => {
			clearTimeout(timer);
			reject(signal.reason);
		};
		signal.addEventListener('abort', abort, { once: true });
	});
}

function httpRetryDelayMs(response, attempt, baseDelayMs) {
	const value = response.headers.get('retry-after');
	if (value !== null) {
		if (/^\d+$/u.test(value)) return Number(value) * 1000;
		const at = Date.parse(value);
		if (!Number.isNaN(at)) return Math.max(0, at - Date.now());
	}
	return baseDelayMs * (2 ** (attempt - 1));
}

export class WanglabMcpSearchProvider {
	id = WANGLAB_MCP_SEARCH_PROVIDER_ID;

	constructor(options) {
		this.options = options;
	}

	available() {
		return URL.canParse(this.options.endpoint)
			&& Number.isSafeInteger(this.options.numResults)
			&& this.options.numResults > 0
			&& Number.isSafeInteger(this.options.contextMaxCharacters)
			&& this.options.contextMaxCharacters > 0
			&& Number.isSafeInteger(this.options.maxResponseBytes)
			&& this.options.maxResponseBytes > 0
			&& Number.isSafeInteger(this.options.maxAttempts)
			&& this.options.maxAttempts > 0
			&& Number.isSafeInteger(this.options.retryBaseDelayMs)
			&& this.options.retryBaseDelayMs >= 0
			&& Number.isSafeInteger(this.options.timeoutMs)
			&& this.options.timeoutMs > 0;
	}

	async search(request, signal) {
		if (signal?.aborted) {
			throw new WebError('MCP search aborted', 'WEB_ABORTED', { cause: signal.reason });
		}
		const numResults = request.maxResults ?? this.options.numResults;
		const d = deadline(signal, this.options.timeoutMs, SEARCH_TIMEOUT_CODE);
		try {
			let response;
			for (let attempt = 1; attempt <= this.options.maxAttempts; attempt += 1) {
				let retryDelayMs;
				try {
					response = await fetch(this.options.endpoint, {
						method: 'POST',
						redirect: 'error',
						headers: {
							accept: 'application/json, text/event-stream',
							'content-type': 'application/json',
							'user-agent': 'wanglab-harness/0.6.0'
						},
						body: JSON.stringify({
							jsonrpc: '2.0',
							id: 1,
							method: 'tools/call',
							params: {
								name: 'web_search_exa',
								arguments: {
									query: request.query,
									type: 'auto',
									numResults,
									livecrawl: 'fallback',
									contextMaxCharacters: this.options.contextMaxCharacters
								}
							}
						}),
						signal: d.signal
					});
				} catch (error) {
					if (d.signal.aborted || attempt === this.options.maxAttempts) {
						throw searchFailure(error, d.signal, this.options.timeoutMs, 'request');
					}
					retryDelayMs = this.options.retryBaseDelayMs * (2 ** (attempt - 1));
				}
				if (retryDelayMs === undefined) {
					const transient = response.status === 429
						|| (response.status >= 500 && response.status <= 599);
					if (response.ok || !transient || attempt === this.options.maxAttempts) break;
					retryDelayMs = httpRetryDelayMs(response, attempt, this.options.retryBaseDelayMs);
					await response.body?.cancel();
				}
				try {
					await waitForRetry(retryDelayMs, d.signal);
				} catch (waitError) {
					throw searchFailure(waitError, d.signal, this.options.timeoutMs, 'request');
				}
			}
			if (response === undefined) {
				throw new WebError('MCP search request produced no response', 'WEB_PROVIDER_ERROR');
			}
			if (!response.ok) {
				throw new WebError(`MCP search API error (HTTP ${response.status})`, 'WEB_PROVIDER_ERROR');
			}
			let body;
			try {
				body = await boundedResponseText(response, this.options.maxResponseBytes, d.signal);
			} catch (error) {
				if (error instanceof WebError) throw error;
				throw searchFailure(error, d.signal, this.options.timeoutMs, 'response');
			}
			const sources = parseMcpSearchSources(mcpSearchText(body));
			if (sources.length === 0) {
				throw new WebError('MCP search returned no citeable sources', 'WEB_PROVIDER_ERROR');
			}
			return { sources, truncated: false };
		} finally {
			d[Symbol.dispose]();
		}
	}
}

export function apply(ctx, config) {
	ctx.web.registerSearchProvider(
		new WanglabMcpSearchProvider({
			endpoint: config.endpoint ?? WANGLAB_MCP_SEARCH_ENDPOINT,
			numResults: config.numResults ?? DEFAULT_NUM_RESULTS,
			contextMaxCharacters: config.contextMaxCharacters ?? DEFAULT_CONTEXT_CHARACTERS,
			maxResponseBytes: config.maxResponseBytes ?? DEFAULT_MAX_RESPONSE_BYTES,
			maxAttempts: config.maxAttempts ?? DEFAULT_MAX_ATTEMPTS,
			retryBaseDelayMs: config.retryBaseDelayMs ?? DEFAULT_RETRY_BASE_DELAY_MS,
			timeoutMs: config.timeoutMs ?? WANGLAB_MCP_SEARCH_TIMEOUT_MS
		})
	);
}
