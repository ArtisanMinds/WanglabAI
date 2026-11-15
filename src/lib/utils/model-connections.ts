export type ModelConnectionConfig = Record<string, unknown> & {
	name?: string;
	enable?: boolean;
	api_type?: string;
	auth_type?: string;
	connection_type?: string;
	headers?: Record<string, string>;
	tags?: { name: string }[];
};

export type ModelConnection = { url: string; key: string; config: ModelConnectionConfig };

export type ModelConnectionGroup = { indices: number[]; connection: ModelConnection };

function sameConfiguration(a: unknown, b: unknown): boolean {
	if (a === b) return true;
	if (a === null || b === null || typeof a !== 'object' || typeof b !== 'object') return false;
	if (Array.isArray(a) !== Array.isArray(b)) return false;
	const entries = Object.entries(a);
	const other = b as Record<string, unknown>;
	return (
		entries.length === Object.keys(other).length &&
		entries.every(
			([key, value]) => Object.hasOwn(other, key) && sameConfiguration(value, other[key])
		)
	);
}

function routeConfiguration(connection: ModelConnection) {
	const { models, model_ids, ...config } = connection.config;
	return {
		url: connection.url.replace(/\/+$/, ''),
		key: connection.key,
		config: {
			...config,
			name: config.name?.trim() ?? '',
			api_type: connectionApiType(config.api_type),
			auth_type: config.auth_type ?? 'bearer',
			connection_type: config.connection_type ?? 'external',
			enable: config.enable ?? true,
			headers: config.headers ?? {},
			tags: config.tags ?? []
		}
	};
}

/** Present identical endpoints together while keeping every stored route slot. */
export function groupModelConnections(connections: ModelConnection[]): ModelConnectionGroup[] {
	const groups: number[][] = [];
	for (const [index, connection] of connections.entries()) {
		const rows = connectionModelDrafts(connection.config);
		const group =
			rows.length > 0 && connectionApiType(connection.config.api_type) !== 'mix_think'
				? groups.find((indices) => {
						const existing = indices.flatMap((at) => connectionModelDrafts(connections[at].config));
						return (
							existing.length > 0 &&
							sameConfiguration(
								routeConfiguration(connections[indices[0]]),
								routeConfiguration(connection)
							) &&
							rows.every((row) => !existing.some((item) => item.id === row.id))
						);
					})
				: undefined;
		if (group) group.push(index);
		else groups.push([index]);
	}
	return groups.map((indices) => {
		const connection = connections[indices[0]];
		if (indices.length === 1) return { indices, connection };
		const { model_ids, ...config } = connection.config;
		return {
			indices,
			connection: {
				...connection,
				config: {
					...config,
					models: indices.flatMap((index) =>
						connectionModelDrafts(connections[index].config).map((row) => ({
							...(row.source !== null && typeof row.source === 'object' ? row.source : {}),
							id: row.id,
							name: row.name,
							__connectionIndex: index
						}))
					)
				}
			}
		};
	});
}

/** A merged editor keeps changed IDs, aliases, and provider metadata on their original route. */
export function splitModelConnectionGroup(
	indices: number[],
	connection: ModelConnection
): Map<number, ModelConnection> {
	if (indices.length === 1) return new Map([[indices[0], connection]]);
	const models = Array.isArray(connection.config.models) ? connection.config.models : [];
	const byIndex = new Map(indices.map((index) => [index, [] as Record<string, unknown>[]]));
	for (const model of models) {
		const { __connectionIndex, ...record } = model;
		const index = indices.includes(__connectionIndex) ? __connectionIndex : indices[0];
		byIndex.get(index)!.push(record);
	}
	return new Map(
		indices.map((index) => [
			index,
			{
				...connection,
				config: {
					...connection.config,
					models: byIndex.get(index),
					enable: (connection.config.enable ?? true) && byIndex.get(index)!.length > 0
				}
			}
		])
	);
}

/**
 * Resolve saved settings by exact route ID or the connection's explicit display alias.
 * Each saved record belongs to at most one connection row: exact IDs claim first, then
 * native IDs and display names in row order. Every returned ID is unique.
 */
export function mergeManagedConnectionModels<
	Base extends { id: string; name: string; catalogModelId?: string; meta?: { tags?: { name: string }[] }; info?: { meta?: Record<string, unknown> } },
	Managed extends {
		id: string;
		name: string;
		meta?: { catalogModelId?: string; tags?: { name: string }[]; [key: string]: unknown };
	}
>(baseModels: Base[], managedModels: Managed[]) {
	const byId = new Map(managedModels.map((model) => [model.id, model]));
	const byNativeId = new Map<string, Managed>();
	for (const model of managedModels) {
		const nativeId = model.meta?.catalogModelId;
		if (nativeId && !byNativeId.has(nativeId)) byNativeId.set(nativeId, model);
	}
	const claimed = new Set<Managed>();
	const owners = baseModels.map((model) => {
		const managed = byId.get(model.id);
		if (managed === undefined || claimed.has(managed)) return undefined;
		claimed.add(managed);
		return managed;
	});
	for (const [index, model] of baseModels.entries()) {
		if (owners[index] !== undefined || byId.has(model.id)) continue;
		const managed = [byNativeId.get(model.catalogModelId ?? model.id), byId.get(model.name)]
			.find((candidate) => candidate !== undefined && !claimed.has(candidate));
		if (managed === undefined) continue;
		claimed.add(managed);
		owners[index] = managed;
	}
	const listed = new Set<string>();
	return baseModels.flatMap((model, index) => {
		const managed = owners[index];
		const meta = model.meta || managed?.meta ? { ...model.meta, ...managed?.meta } : undefined;
		if (meta && model.meta?.tags?.length && (!meta.tags?.length || meta.tags[0].name === 'Default')) {
			meta.tags = model.meta.tags;
		}
		const info = model.info && meta ? { ...model.info, meta: { ...model.info.meta, ...meta } } : model.info;
		const merged = { ...model, is_active: true, ...managed, ...(meta ? { meta } : {}), ...(info ? { info } : {}), name: model.name };
		if (listed.has(merged.id)) return [];
		listed.add(merged.id);
		return [merged];
	});
}

type ModelFields = {
	id: string;
	name: string;
	catalogProvider?: string;
	contextWindow?: number;
	maxTokens?: number;
};

export type ConnectionModelDraft = ModelFields & {
	source?: unknown;
	sourceId?: string;
};

const modelSource = (config: ModelConnectionConfig) =>
	'models' in config ? config.models : config.model_ids;

const capacity = (value: unknown): number | undefined => {
	const number = Number(value);
	return typeof value !== 'boolean' && Number.isSafeInteger(number) && number > 0
		? number
		: undefined;
};

function modelFields(value: unknown, api: string, sourceId?: string): ModelFields {
	if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
		const model = value as Record<string, unknown>;
		const id = String(sourceId ?? model.id ?? model.model ?? '').trim();
		const rawProvider = String(
			model.catalogProvider ?? model.catalog_provider ?? model.provider_family ?? model.family ?? ''
		).trim();
		const provider = ['zhipu', 'zhipu-ai', 'zhipu ai', 'z.ai', 'z-ai', 'glm'].includes(rawProvider.toLowerCase())
			? 'zai'
			: rawProvider;
		return {
			id,
			name: String(model.name ?? model.display_name ?? ''),
			catalogProvider: provider,
			contextWindow: capacity(model.contextWindow ?? model.context_window ?? model.context_length),
			maxTokens: capacity(model.maxTokens ?? model.max_tokens ?? model.max_output_tokens)
		};
	}
	const parts = String(value ?? '')
		.split(';')
		.map((part) => part.trim());
	const upstream = api === 'mix_think' && parts.length === 3 ? parts[1] : parts.at(-1);
	const id = (sourceId ?? upstream ?? '').split(',', 1)[0].trim();
	return { id, name: parts.length > 1 ? parts[0] : '', catalogProvider: '' };
}

/** Edit the fields exposed by the provider form while retaining the original model records. */
export function connectionModelDrafts(config: ModelConnectionConfig): ConnectionModelDraft[] {
	const source = modelSource(config);
	const api = connectionApiType(config.api_type);
	if (Array.isArray(source)) {
		return source.map((value) => ({ ...modelFields(value, api), source: value }));
	}
	if (source !== null && typeof source === 'object') {
		return Object.entries(source).map(([id, value]) => ({
			...modelFields(value, api, id),
			source: value,
			sourceId: id
		}));
	}
	return [];
}

const fieldAliases = {
	id: ['id', 'model'],
	name: ['name', 'display_name'],
	catalogProvider: ['catalogProvider', 'catalog_provider', 'provider_family', 'family'],
	contextWindow: ['contextWindow', 'context_window', 'context_length'],
	maxTokens: ['maxTokens', 'max_tokens', 'max_output_tokens']
} as const;

/** Apply only edited model fields; unknown metadata and untouched legacy rows survive a save. */
export function withConnectionModels(
	config: ModelConnectionConfig,
	models: ConnectionModelDraft[]
): ModelConnectionConfig {
	const before = connectionModelDrafts(config);
	const fields = Object.keys(fieldAliases) as (keyof ModelFields)[];
	if (
		before.length === models.length &&
		models.every((model, index) => fields.every((field) => model[field] === before[index][field]))
	)
		return config;

	const api = connectionApiType(config.api_type);
	const serialize = (model: ConnectionModelDraft, mapping: boolean): unknown => {
		const original = modelFields(model.source, api, model.sourceId);
		const changed = fields.filter((field) => model[field] !== original[field]);
		if (model.source !== undefined && changed.length === 0) return model.source;
		if (api === 'mix_think' && typeof model.source === 'string') {
			const parts = model.source.split(';');
			parts[0] = model.name.trim() || model.id.trim();
			parts[1] = model.id.trim();
			return parts.join(';');
		}
		const record: Record<string, unknown> =
			model.source !== null && typeof model.source === 'object' && !Array.isArray(model.source)
				? { ...(model.source as Record<string, unknown>) }
				: { id: model.id.trim(), ...(model.name.trim() && { name: model.name.trim() }) };
		for (const field of changed) {
			for (const alias of fieldAliases[field]) delete record[alias];
			const value = model[field];
			if (value !== undefined && (typeof value !== 'string' || value.trim() !== ''))
				record[field] = typeof value === 'string' ? value.trim() : value;
		}
		if (mapping) delete record.id;
		return record;
	};
	const source = modelSource(config);
	const updated = { ...config };
	delete updated.model_ids;
	return {
		...updated,
		models: Array.isArray(source)
			? models.map((model) => serialize(model, false))
			: Object.fromEntries(models.map((model) => [model.id.trim(), serialize(model, true)]))
	};
}

/** Canonical connection protocol names used by OpenWebUI's provider routers. */
export function connectionApiType(value: unknown): string {
	const api = String(value ?? '')
		.trim()
		.toLowerCase()
		.replaceAll('_', '-');
	return (
		{
			'': 'openai',
			chat: 'openai',
			'chat-completions': 'openai',
			'openai-completions': 'openai',
			response: 'responses',
			'openai-response': 'responses',
			'openai-responses': 'responses',
			messages: 'anthropic',
			'anthropic-message': 'anthropic',
			'anthropic-messages': 'anthropic',
			google: 'gemini',
			'gemini-content': 'gemini',
			'google-generative-ai': 'gemini',
			'mix-think': 'mix_think'
		}[api] ?? api
	);
}

export const CONNECTION_API_ORDER = ['openai', 'responses', 'anthropic', 'gemini', 'image'];

/** Protocol names shared by connection rows and the connection editor. */
export function connectionApiLabel(value: unknown): string {
	const api = connectionApiType(value);
	return (
		{
			openai: 'Chat Completions',
			responses: 'OpenAI Responses',
			anthropic: 'Claude Message',
			gemini: 'Google Gemini',
			image: 'Image Generation',
			mix_think: 'Mix Think'
		}[api] ?? api
	);
}
