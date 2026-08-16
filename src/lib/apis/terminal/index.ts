export type FileEntry = {
	name: string;
	type: 'file' | 'directory';
	size?: number;
	modified?: number;
};

export type ListeningPort = {
	port: number;
	pid: number | null;
	process: string | null;
};

export type TerminalFeatures = {
	terminal?: boolean;
};

export type TerminalConnectionConfig = {
	enable?: boolean;
	agent_policy_enabled?: boolean;
	agent_policy_id?: string;
	access_grants?: unknown[];
	[key: string]: unknown;
};

export type TerminalConnection = {
	id?: string;
	url: string;
	key?: string;
	name?: string;
	auth_type?: string;
	path?: string;
	enabled?: boolean;
	agent_policy_enabled?: boolean;
	agent_default?: boolean;
	config?: TerminalConnectionConfig;
	error?: unknown;
	[key: string]: unknown;
};

export type TerminalLogEntry = {
	seq: number;
	type: 'stdout' | 'stderr' | 'output' | string;
	data: string;
};

export type TerminalProcessLogPage = {
	id: string;
	command: string;
	status: string;
	exit_code: number | null;
	output: TerminalLogEntry[];
	next_seq: number;
	oldest_seq: number;
	lossy: boolean;
	truncated: boolean;
	protocol: 'seq' | 'offset';
	next_offset: number | null;
	cursor_reset: boolean;
};

import { WEBUI_API_BASE_URL } from '$lib/constants';

export type TerminalServer = {
	id: string;
	url: string;
	name: string;
	agent_policy_enabled: boolean;
	agent_default: boolean;
};

export const getTerminalServers = async (token: string): Promise<TerminalServer[]> => {
	const res = await fetch(`${WEBUI_API_BASE_URL}/terminals/`, {
		headers: {
			Authorization: `Bearer ${token}`
		}
	}).catch(() => null);
	if (!res || !res.ok) return [];
	return res.json().catch(() => []);
};

export const getTerminalConfig = async (
	baseUrl: string,
	apiKey: string
): Promise<{ features: TerminalFeatures } | null> => {
	const url = `${baseUrl.replace(/\/$/, '')}/api/config`;
	const res = await fetch(url, {
		headers: { Authorization: `Bearer ${apiKey}` }
	}).catch(() => null);
	if (!res || !res.ok) return null;
	return res.json().catch(() => null);
};

export const getCwd = async (baseUrl: string, apiKey: string): Promise<string | null> => {
	const url = `${baseUrl.replace(/\/$/, '')}/files/cwd`;
	const res = await fetch(url, {
		headers: { Authorization: `Bearer ${apiKey}` }
	}).catch(() => null);
	if (!res || !res.ok) return null;
	const json = await res.json().catch(() => null);
	return json?.cwd ?? null;
};

export const listFiles = async (
	baseUrl: string,
	apiKey: string,
	path: string = '/'
): Promise<FileEntry[] | null> => {
	// The endpoint uses `directory` as the query param name
	const url = `${baseUrl.replace(/\/$/, '')}/files/list?directory=${encodeURIComponent(path)}`;
	const res = await fetch(url, {
		headers: { Authorization: `Bearer ${apiKey}` }
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.error('open-terminal listFiles error:', err);
			return null;
		});
	return res?.entries ?? null;
};

export const readFile = async (
	baseUrl: string,
	apiKey: string,
	path: string
): Promise<string | null> => {
	const url = `${baseUrl.replace(/\/$/, '')}/files/read?path=${encodeURIComponent(path)}`;
	const res = await fetch(url, {
		headers: { Authorization: `Bearer ${apiKey}` }
	}).catch((err) => {
		console.error('open-terminal readFile error:', err);
		return null;
	});

	if (!res || !res.ok) return null;

	const contentType = res.headers.get('content-type') ?? '';
	if (contentType.startsWith('image/') || contentType.startsWith('application/octet')) {
		// Binary — return a placeholder
		return `[Binary file: ${contentType}]`;
	}

	// Text files: endpoint returns JSON { path, total_lines, content }
	// Binary image files: endpoint returns raw bytes (handled above)
	const json = await res.json().catch(() => null);
	return json?.content ?? null;
};

export const downloadFileBlob = async (
	baseUrl: string,
	apiKey: string,
	path: string
): Promise<{ blob: Blob; filename: string } | null> => {
	const url = `${baseUrl.replace(/\/$/, '')}/files/view?path=${encodeURIComponent(path)}`;
	const res = await fetch(url, {
		headers: { Authorization: `Bearer ${apiKey}` }
	}).catch(() => null);

	if (!res || !res.ok) return null;

	const filename = path.split('/').pop() ?? 'file';
	const blob = await res.blob().catch(() => null);
	if (!blob) return null;
	return { blob, filename };
};

export const uploadToTerminal = async (
	baseUrl: string,
	apiKey: string,
	directory: string,
	file: File
): Promise<{ path: string; size: number } | null> => {
	const url = `${baseUrl.replace(/\/$/, '')}/files/upload?directory=${encodeURIComponent(directory)}`;
	const body = new FormData();
	body.append('file', file);
	const res = await fetch(url, {
		method: 'POST',
		headers: { Authorization: `Bearer ${apiKey}` },
		body
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.error('open-terminal uploadToTerminal error:', err);
			return null;
		});
	return res;
};

export const createDirectory = async (
	baseUrl: string,
	apiKey: string,
	path: string
): Promise<{ path: string } | null> => {
	const url = `${baseUrl.replace(/\/$/, '')}/files/mkdir`;
	const res = await fetch(url, {
		method: 'POST',
		headers: {
			Authorization: `Bearer ${apiKey}`,
			'Content-Type': 'application/json'
		},
		body: JSON.stringify({ path })
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.error('open-terminal createDirectory error:', err);
			return null;
		});
	return res;
};

export const deleteEntry = async (
	baseUrl: string,
	apiKey: string,
	path: string
): Promise<{ path: string; type: string } | null> => {
	const url = `${baseUrl.replace(/\/$/, '')}/files/delete?path=${encodeURIComponent(path)}`;
	const res = await fetch(url, {
		method: 'DELETE',
		headers: { Authorization: `Bearer ${apiKey}` }
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.error('open-terminal deleteEntry error:', err);
			return null;
		});
	return res;
};

export const setCwd = async (
	baseUrl: string,
	apiKey: string,
	path: string
): Promise<{ cwd: string } | null> => {
	const url = `${baseUrl.replace(/\/$/, '')}/files/cwd`;
	const res = await fetch(url, {
		method: 'POST',
		headers: {
			Authorization: `Bearer ${apiKey}`,
			'Content-Type': 'application/json'
		},
		body: JSON.stringify({ path })
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.error('open-terminal setCwd error:', err);
			return null;
		});
	return res;
};

export const moveEntry = async (
	baseUrl: string,
	apiKey: string,
	source: string,
	destination: string
): Promise<{ source: string; destination: string } | { error: string }> => {
	const url = `${baseUrl.replace(/\/$/, '')}/files/move`;
	const res = await fetch(url, {
		method: 'POST',
		headers: {
			Authorization: `Bearer ${apiKey}`,
			'Content-Type': 'application/json'
		},
		body: JSON.stringify({ source, destination })
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.error('open-terminal moveEntry error:', err);
			return { error: err?.detail ?? 'Move failed' };
		});
	return res;
};

export const getListeningPorts = async (
	baseUrl: string,
	apiKey: string
): Promise<ListeningPort[]> => {
	const url = `${baseUrl.replace(/\/$/, '')}/ports`;
	const res = await fetch(url, {
		headers: { Authorization: `Bearer ${apiKey}` }
	}).catch(() => null);
	if (!res || !res.ok) return [];
	const json = await res.json().catch(() => null);
	return json?.ports ?? [];
};

export const getPortProxyUrl = (baseUrl: string, port: number, path: string = ''): string => {
	return `${baseUrl.replace(/\/$/, '')}/proxy/${port}/${path}`;
};

const integerOr = (value: unknown, fallback: number): number => {
	const parsed = typeof value === 'number' ? value : Number(value);
	return Number.isSafeInteger(parsed) ? parsed : fallback;
};

const objectOrEmpty = (value: unknown): Record<string, unknown> =>
	typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : {};

export const normalizeTerminalProcessLog = (
	data: unknown,
	afterSeq: number = -1,
	requestedOffset: number = Math.max(0, afterSeq + 1)
): TerminalProcessLogPage => {
	const raw = objectOrEmpty(data);
	const rawOutput: unknown[] = Array.isArray(raw.output)
		? raw.output
		: Array.isArray(raw.items)
			? raw.items
			: [];
	const nativeSequenceProtocol =
		raw.next_seq !== undefined ||
		raw.oldest_seq !== undefined ||
		rawOutput.some((value) => Number.isSafeInteger(objectOrEmpty(value).seq));

	if (nativeSequenceProtocol) {
		const output = rawOutput
			.map((value) => {
				const entry = objectOrEmpty(value);
				return {
					seq: integerOr(entry.seq, -1),
					type: String(entry.type ?? 'output'),
					data: String(entry.data ?? '')
				};
			})
			.filter((entry: TerminalLogEntry) => entry.seq >= 0);
		const nextSeq = integerOr(raw.next_seq, output.at(-1)?.seq ?? afterSeq);
		const oldestSeq = integerOr(raw.oldest_seq, output[0]?.seq ?? Math.max(0, nextSeq + 1));

		return {
			id: String(raw.id ?? ''),
			command: String(raw.command ?? ''),
			status: String(raw.status ?? 'running'),
			exit_code: raw.exit_code == null ? null : integerOr(raw.exit_code, 0),
			output,
			next_seq: nextSeq,
			oldest_seq: oldestSeq,
			lossy: Boolean(raw.lossy) || afterSeq < oldestSeq - 1,
			truncated: Boolean(raw.truncated),
			protocol: 'seq',
			next_offset: null,
			cursor_reset: false
		};
	}

	requestedOffset = Math.max(0, requestedOffset);
	const nextOffset = Math.max(0, integerOr(raw.next_offset, requestedOffset + rawOutput.length));
	const cursorReset = nextOffset < requestedOffset;
	const sourceFirstOffset = cursorReset
		? 0
		: Math.max(requestedOffset, nextOffset - rawOutput.length);
	const firstSequence = afterSeq + 1;
	const output = rawOutput.map((value, index: number) => {
		const entry = objectOrEmpty(value);
		return {
			seq: firstSequence + index,
			type: String(entry.type ?? 'output'),
			data: String(entry.data ?? '')
		};
	});
	const missedPrefix = sourceFirstOffset > requestedOffset;

	return {
		id: String(raw.id ?? ''),
		command: String(raw.command ?? ''),
		status: String(raw.status ?? 'running'),
		exit_code: raw.exit_code == null ? null : integerOr(raw.exit_code, 0),
		output,
		next_seq: output.at(-1)?.seq ?? afterSeq,
		oldest_seq: output[0]?.seq ?? Math.max(0, afterSeq + 1),
		lossy: Boolean(raw.lossy) || cursorReset || missedPrefix,
		truncated: Boolean(raw.truncated),
		protocol: 'offset',
		next_offset: nextOffset,
		cursor_reset: cursorReset
	};
};

export const getTerminalProcessStatus = async (
	baseUrl: string,
	apiKey: string,
	processId: string,
	options: {
		afterSeq?: number;
		offset?: number;
		wait?: number;
		tail?: number;
		sessionId?: string;
		signal?: AbortSignal;
	} = {}
): Promise<TerminalProcessLogPage | null> => {
	const afterSeq = options.afterSeq ?? -1;
	const offset = Math.max(0, options.offset ?? afterSeq + 1);
	const params = new URLSearchParams({
		after_seq: String(afterSeq),
		offset: String(offset)
	});
	if (options.wait !== undefined) params.set('wait', String(options.wait));
	if (options.tail !== undefined) params.set('tail', String(options.tail));

	const headers: Record<string, string> = { Authorization: `Bearer ${apiKey}` };
	if (options.sessionId) headers['X-Session-Id'] = options.sessionId;

	const url = `${baseUrl.replace(/\/$/, '')}/execute/${encodeURIComponent(processId)}/status?${params}`;
	const res = await fetch(url, { headers, signal: options.signal }).catch(() => null);
	if (!res || !res.ok) return null;
	const data = await res.json().catch(() => null);
	return data ? normalizeTerminalProcessLog(data, afterSeq, offset) : null;
};

// ---------------------------------------------------------------------------
// Notebook execution
// ---------------------------------------------------------------------------

export const createNotebookSession = async (
	baseUrl: string,
	apiKey: string,
	path: string
): Promise<{ id: string; kernel: string; status: string } | { error: string }> => {
	const url = `${baseUrl.replace(/\/$/, '')}/notebooks`;
	const res = await fetch(url, {
		method: 'POST',
		headers: {
			Authorization: `Bearer ${apiKey}`,
			'Content-Type': 'application/json'
		},
		body: JSON.stringify({ path })
	})
		.then(async (res) => {
			if (!res.ok) {
				const body = await res.json().catch(() => ({}));
				return { error: body?.detail ?? `HTTP ${res.status}` };
			}
			return res.json();
		})
		.catch((err) => {
			console.error('open-terminal createNotebookSession error:', err);
			return { error: 'Connection failed' };
		});
	return res;
};

export const executeNotebookCell = async (
	baseUrl: string,
	apiKey: string,
	sessionId: string,
	cellIndex: number,
	source?: string
): Promise<
	{ status: string; execution_count?: number; outputs: unknown[] } | { error: string }
> => {
	const url = `${baseUrl.replace(/\/$/, '')}/notebooks/${sessionId}/execute`;
	const body: Record<string, unknown> = { cell_index: cellIndex };
	if (source !== undefined) body.source = source;

	const res = await fetch(url, {
		method: 'POST',
		headers: {
			Authorization: `Bearer ${apiKey}`,
			'Content-Type': 'application/json'
		},
		body: JSON.stringify(body)
	})
		.then(async (res) => {
			if (!res.ok) {
				const body = await res.json().catch(() => ({}));
				return { error: body?.detail ?? `HTTP ${res.status}` };
			}
			return res.json();
		})
		.catch((err) => {
			console.error('open-terminal executeNotebookCell error:', err);
			return { error: 'Connection failed' };
		});
	return res;
};

export const stopNotebookSession = async (
	baseUrl: string,
	apiKey: string,
	sessionId: string
): Promise<boolean> => {
	const url = `${baseUrl.replace(/\/$/, '')}/notebooks/${sessionId}`;
	const res = await fetch(url, {
		method: 'DELETE',
		headers: { Authorization: `Bearer ${apiKey}` }
	}).catch(() => null);
	return res?.ok ?? false;
};
