import { describe, expect, it } from 'vitest';
import { modelGroupName } from './model-groups';
import {
	connectionApiLabel,
	connectionApiType,
	connectionModelDrafts,
	mergeManagedConnectionModels,
	groupModelConnections,
	splitModelConnectionGroup,
	withConnectionModels
} from './model-connections';

describe('managed connection models', () => {
	it('shows the saved group when the connection row still contains old metadata', () => {
		const [model] = mergeManagedConnectionModels(
			[{ id: 'kimi-k3.1-pro', name: 'Kimi', info: { meta: { tags: [{ name: 'Default' }] } } }],
			[{ id: 'kimi-k3.1-pro', name: 'Kimi', meta: { tags: [{ name: 'Moonshot AI' }] } }]
		);
		expect(modelGroupName(model)).toBe('Moonshot AI');
	});

	it.each([[undefined], [[]], [[{ name: 'Default' }]]])('initializes the provider group over an unassigned saved group: %j', (tags) => {
		const [model] = mergeManagedConnectionModels(
			[{ id: 'claude-opus-5-5', name: 'Claude Opus 5.5', meta: { tags: [{ name: 'Anthropic' }] } }],
			[{ id: 'claude-opus-5-5', name: 'Claude Opus 5.5', meta: { tags, max_context_tokens: 256000 } }]
		);
		expect(model.meta).toEqual({ tags: [{ name: 'Anthropic' }], max_context_tokens: 256000 });
	});

	it('keeps a manually selected group while merging connection defaults', () => {
		const [model] = mergeManagedConnectionModels(
			[{ id: 'model', name: 'Model', meta: { tags: [{ name: 'Anthropic' }] } }],
			[{ id: 'model', name: 'Model', meta: { tags: [{ name: 'Research' }] } }]
		);
		expect(model.meta.tags).toEqual([{ name: 'Research' }]);
	});

	it('keeps saved icons and edit IDs when a connection uses the native route ID', () => {
		const saved = {
			id: 'ChatGPT 5.5',
			name: 'Research',
			meta: { profile_image_url: '/openai.webp', max_context_tokens: 256000 },
			is_active: false
		};
		const result = mergeManagedConnectionModels(
			[{ id: 'gpt-5.5', name: 'ChatGPT 5.5', openai: { id: 'gpt-5.5' }, urlIdx: 2 }],
			[saved]
		);
		expect(result).toEqual([
			{ ...saved, name: 'ChatGPT 5.5', openai: { id: 'gpt-5.5' }, urlIdx: 2 }
		]);
	});

	it('prefers a saved native ID over another record named by the connection alias', () => {
		const result = mergeManagedConnectionModels(
			[{ id: 'native', name: 'Alias' }],
			[
				{ id: 'Alias', name: 'Alias' },
				{ id: 'native', name: 'Saved Native' }
			]
		);
		expect(result[0]).toMatchObject({ id: 'native', name: 'Alias' });
	});

	it('keeps settings and edit identity after the connection display name changes', () => {
		const managed = {
			id: 'Old Name',
			name: 'Old Name',
			is_active: false,
			meta: { catalogModelId: 'native' }
		};
		expect(mergeManagedConnectionModels([{ id: 'native', name: 'New Name' }], [managed])).toEqual([
			{ ...managed, name: 'New Name' }
		]);
	});

	it('lets one saved record own only one connection row', () => {
		const saved = { id: 'Research', name: 'Research', meta: { catalogModelId: 'native' } };
		const result = mergeManagedConnectionModels(
			[
				{ id: 'native', name: 'Primary', catalogModelId: 'native' },
				{ id: 'native-mirror', name: 'Mirror', catalogModelId: 'native' }
			],
			[saved]
		);
		expect(result.map((model) => model.id)).toEqual(['Research', 'native-mirror']);
	});

	it('lets an exact ID claim its record before an alias row seen earlier', () => {
		const result = mergeManagedConnectionModels(
			[
				{ id: 'alias-row', name: 'native' },
				{ id: 'native', name: 'Native' }
			],
			[{ id: 'native', name: 'Saved Native' }]
		);
		expect(result.map((model) => model.id)).toEqual(['alias-row', 'native']);
	});

	it('lists a model ID once when two connections expose it', () => {
		const result = mergeManagedConnectionModels(
			[
				{ id: 'native', name: 'First', urlIdx: 0 },
				{ id: 'native', name: 'Second', urlIdx: 1 }
			],
			[]
		);
		expect(result).toEqual([{ id: 'native', name: 'First', urlIdx: 0, is_active: true }]);
	});

	it('does not match an unrelated model by a shared name prefix', () => {
		expect(
			mergeManagedConnectionModels(
				[{ id: 'gpt-6-astra', name: 'ChatGPT 6 Astra' }],
				[{ id: 'ChatGPT 6', name: 'ChatGPT 6' }]
			)
		).toEqual([{ id: 'gpt-6-astra', name: 'ChatGPT 6 Astra', is_active: true }]);
	});
});

describe('connection protocol presentation', () => {
	it.each([
		['openai-completions', 'openai', 'Chat Completions'],
		['openai-responses', 'responses', 'OpenAI Responses'],
		['anthropic-messages', 'anthropic', 'Claude Message'],
		['google-generative-ai', 'gemini', 'Google Gemini'],
		['mix_think', 'mix_think', 'Mix Think']
	])('keeps %s on its configured router', (value, api, label) => {
		expect(connectionApiType(value)).toBe(api);
		expect(connectionApiLabel(value)).toBe(label);
	});
	it('preserves unknown protocols instead of changing them to OpenAI', () => {
		expect(connectionApiType('custom-api')).toBe('custom-api');
	});
});

describe('connection model editing', () => {
	it('records the selected provider for a newly added Responses model', () => {
		const config = { api_type: 'responses', models: [] };
		const saved = withConnectionModels(config, [
			{ id: 'grok-4.7', name: 'Grok 4.7', catalogProvider: 'xai' }
		]);
		expect(saved.models).toEqual([
			{ id: 'grok-4.7', name: 'Grok 4.7', catalogProvider: 'xai' }
		]);
		expect(connectionModelDrafts(saved)[0].catalogProvider).toBe('xai');
	});

	it('shows legacy Zhipu and GLM manufacturer values as Z.AI', () => {
		for (const value of ['zhipu', 'GLM', 'Zhipu AI']) {
			expect(connectionModelDrafts({ models: [{ id: 'glm-5.3', catalogProvider: value }] })[0].catalogProvider)
				.toBe('zai');
		}
	});

	it('changes or clears a provider without retaining a conflicting legacy family', () => {
		const config = {
			models: [{ id: 'native', catalog_provider: 'openai', provider_family: 'openai' }]
		};
		const rows = connectionModelDrafts(config);
		rows[0].catalogProvider = 'xai';
		expect(withConnectionModels(config, rows).models).toEqual([
			{ id: 'native', catalogProvider: 'xai' }
		]);
		rows[0].catalogProvider = '';
		expect(withConnectionModels(config, rows).models).toEqual([{ id: 'native' }]);
	});

	it('combines identical routes while saving renamed models back to their original slots', () => {
		const connections = [
			{
				url: 'https://provider.test/v1',
				key: 'one',
				config: { api_type: 'openai', models: { a: { name: 'A', catalogProvider: 'openai' } } }
			},
			{
				url: 'https://provider.test/v1/',
				key: 'one',
				config: {
					api_type: 'openai-completions',
					connection_type: 'external',
					name: '',
					tags: [],
					models: [{ id: 'b', name: 'B', catalogProvider: 'deepseek', maxTokens: 4096 }]
				}
			}
		];
		const [group] = groupModelConnections(connections);
		expect(group.indices).toEqual([0, 1]);
		const rows = connectionModelDrafts(group.connection.config);
		rows[1].id = 'b-new';
		rows[1].name = 'Renamed';
		const saved = splitModelConnectionGroup(group.indices, {
			...group.connection,
			config: withConnectionModels(group.connection.config, rows)
		});
		expect(saved.get(0)?.config.models).toEqual([
			{ id: 'a', name: 'A', catalogProvider: 'openai' }
		]);
		expect(saved.get(1)?.config.models).toEqual([
			{ id: 'b-new', name: 'Renamed', catalogProvider: 'deepseek', maxTokens: 4096 }
		]);
	});

	it('keeps different credentials, endpoints and protocols separate', () => {
		const base = {
			url: 'https://provider.test/v1',
			key: 'one',
			config: { api_type: 'openai', models: ['a'] }
		};
		expect(
			groupModelConnections([
				base,
				{ ...base, key: 'two', config: { ...base.config, models: ['b'] } },
				{ ...base, url: 'https://other.test/v1', config: { ...base.config, models: ['c'] } },
				{ ...base, config: { api_type: 'responses', models: ['d'] } }
			])
		).toHaveLength(4);
	});

	it('does not turn an emptied constituent route into automatic model discovery', () => {
		const saved = splitModelConnectionGroup([1, 4], {
			url: 'https://provider.test/v1',
			key: 'one',
			config: {
				api_type: 'openai',
				models: [{ id: 'b', name: 'B', __connectionIndex: 1 }]
			}
		});
		expect(saved.get(1)?.config.enable).toBe(true);
		expect(saved.get(4)?.config).toMatchObject({ enable: false, models: [] });
	});

	it('keeps the connection protocol and unedited capability metadata when renaming a model', () => {
		const model = {
			name: 'GPT',
			catalogProvider: 'openai',
			contextWindow: 400000,
			maxTokens: 32768,
			input: ['text', 'image'],
			reasoning: true,
			compat: { supportsStore: false }
		};
		const config = { api_type: 'responses', models: { 'gpt-5.5': model }, prefix_id: 'team' };
		const rows = connectionModelDrafts(config);
		rows[0].name = 'Research';
		expect(withConnectionModels(config, rows)).toEqual({
			...config,
			models: { 'gpt-5.5': { ...model, name: 'Research' } }
		});
	});

	it('removes a cleared capacity including its legacy spelling', () => {
		const config = {
			models: { custom: { name: 'Custom', context_length: 4096, max_tokens: 1024 } }
		};
		const rows = connectionModelDrafts(config);
		rows[0].contextWindow = undefined;
		expect(withConnectionModels(config, rows).models).toEqual({
			custom: { name: 'Custom', max_tokens: 1024 }
		});
	});

	it('keeps an optional display name empty and removes a cleared alias', () => {
		const config = { models: [{ id: 'upstream-a', display_name: 'Alias' }, { id: 'upstream-b' }] };
		const rows = connectionModelDrafts(config);
		expect(rows[1].name).toBe('');
		rows[0].name = ' ';
		const saved = withConnectionModels(config, rows);
		expect(saved.models).toEqual([{ id: 'upstream-a' }, { id: 'upstream-b' }]);
		expect(connectionModelDrafts(saved).map((model) => model.name)).toEqual(['', '']);
	});

	it('renames the route key without leaving the old model in the list', () => {
		const config = { models: { original: { name: 'Original', family: 'openai' } } };
		const rows = connectionModelDrafts(config);
		rows[0].id = 'replacement';
		expect(withConnectionModels(config, rows).models).toEqual({
			replacement: { name: 'Original', family: 'openai' }
		});
	});

	it('removes the stale legacy list when editing structured models', () => {
		const config = {
			models: { current: { name: 'Current', catalogProvider: 'openai' } },
			model_ids: ['Legacy;removed']
		};
		const rows = connectionModelDrafts(config);
		rows[0].name = 'Renamed';
		expect(withConnectionModels(config, rows)).toEqual({
			models: { current: { name: 'Renamed', catalogProvider: 'openai' } }
		});
	});

	it('preserves untouched legacy lists when only the connection changes', () => {
		const config = { api_type: 'mix_think', model_ids: ['Assistant;fast;thinking'] };
		expect(withConnectionModels(config, connectionModelDrafts(config))).toBe(config);
	});

	it('preserves the Mix Think target when its display name changes', () => {
		const config = { api_type: 'mix_think', model_ids: ['Assistant;fast;thinking'] };
		const rows = connectionModelDrafts(config);
		rows[0].name = 'Research';
		expect(withConnectionModels(config, rows).models).toEqual(['Research;fast;thinking']);
	});

	it('keeps other legacy entries intact when adding a model', () => {
		const config = { api_type: 'responses', model_ids: ['Assistant;original,low,high'] };
		const rows = [...connectionModelDrafts(config), { id: 'another', name: 'Another' }];
		expect(withConnectionModels(config, rows)).toEqual({
			api_type: 'responses',
			models: ['Assistant;original,low,high', { id: 'another', name: 'Another' }]
		});
	});

	it('removing every model clears the configured list', () => {
		const config = { models: { custom: { name: 'Custom' } } };
		expect(withConnectionModels(config, []).models).toEqual({});
	});
});
