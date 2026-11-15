import { describe, expect, it } from 'vitest';
import { collectModelGroups, groupModelDirectory, modelGroupIconUrl, modelGroupName, retainCatalogModelIds } from './model-groups';

describe('administrator model groups', () => {
	it('normalizes legacy Zhipu and GLM groups to Z.AI while retaining the icon', () => {
		const groups = collectModelGroups(
			[{ id: 'glm-5.3', meta: { tags: [{ name: 'Zhipu' }] } }],
			[{ name: 'GLM', icon_url: '/zai.png' }]
		);
		expect(groups).toEqual([{ name: 'Z.AI', icon_url: '/zai.png' }]);
	});

	it('uses the Wanglab AI icon until the administrator selects a group image', () => {
		for (const name of ['OpenAI', 'Anthropic', 'Moonshot AI', 'Image', 'Default']) {
			expect(modelGroupIconUrl({ name })).toBe('/static/favicon.png');
			expect(modelGroupIconUrl({ name, icon_url: null })).toBe('/static/favicon.png');
		}
		expect(modelGroupIconUrl({ name: 'Research & Methods', icon_url: 'data:image/png;base64,AA==' }))
			.toBe('/api/v1/models/group/profile/image?name=Research%20%26%20Methods');
	});

	it('creates no company groups without configured groups or models', () => {
		expect(collectModelGroups([], [])).toEqual([]);
	});

	it('derives groups from current tags while retaining matching order and icons', () => {
		const models = [{ id: 'flash', tags: [{ name: 'DeepSeek' }] }];
		expect(collectModelGroups(models, [
			{ name: 'Old empty group' }, { name: 'DeepSeek', icon_url: '/deepseek.png' },
			{ name: 'Default' }
		])).toEqual([{ name: 'DeepSeek', icon_url: '/deepseek.png' }]);
	});

	it('keeps an explicit unassigned model in Default instead of its connection group', () => {
		expect(
			modelGroupName({ id: 'gpt-6', tags: [{ name: 'Connection' }], meta: { tags: [] } })
		).toBe('Default');
	});

	it('applies group order before model order without changing model records', () => {
		const models = [
			{ id: 'gpt-6', tags: [{ name: 'GPT' }] },
			{ id: 'sonnet', tags: [{ name: 'Claude' }] },
			{ id: 'opus', tags: [{ name: ' claude ' }] },
			{ id: 'other' }
		];
		const groups = collectModelGroups(models, [{ name: 'Claude', icon_url: '/claude.png' }]);
		const result = groupModelDirectory(models, groups, ['opus', 'gpt-6', 'sonnet']);
		expect(result.map((group) => group.name)).toEqual(['Claude', 'Default', 'GPT']);
		expect(result[0].models.map((model) => model.id)).toEqual(['opus', 'sonnet']);
		expect(result[0].icon_url).toBe('/claude.png');
		expect(result[0].models[0]).toBe(models[2]);
	});
});

describe('saved model ids after a model is removed', () => {
	it('drops ids missing from the catalog and keeps the saved order', () => {
		const catalog = [{ id: 'flash' }, { id: 'pro' }];
		expect(retainCatalogModelIds(['removed', 'pro', 'flash'], catalog)).toEqual(['pro', 'flash']);
		expect(retainCatalogModelIds(['removed'], catalog)).toEqual([]);
	});

	it('keeps every id while the catalog has not loaded', () => {
		expect(retainCatalogModelIds(['removed', 'pro'], [])).toEqual(['removed', 'pro']);
	});
});
