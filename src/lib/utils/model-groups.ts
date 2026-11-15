export type ModelGroupConfig = { name: string; icon_url?: string | null };

type DisplayModel = {
	id: string;
	name?: string;
	tags?: { name: string }[];
	meta?: { tags?: { name: string }[]; capabilities?: { is_image_model?: boolean } };
	info?: { meta?: { tags?: { name: string }[]; capabilities?: { is_image_model?: boolean } } };
};

export const normalizeModelGroup = (value: string) => {
	const normalized = value.normalize('NFKC').replace(/\s+/gu, ' ').trim() || 'Default';
	if (['doubao', '豆包', 'volcengine', 'bytedance'].includes(normalized.toLowerCase())) return 'ByteDance';
	return ['zhipu', 'z.ai', 'zai', 'glm', 'zhipu ai'].includes(normalized.toLowerCase())
		? 'Z.AI'
		: normalized;
};

export const modelGroupKey = (name: string) => normalizeModelGroup(name).toLocaleLowerCase();

export function modelGroupName(model: DisplayModel): string {
	const meta = model.info?.meta ?? model.meta;
	const name = (meta?.tags ?? model.tags ?? [])[0]?.name;
	return normalizeModelGroup(name || (meta?.capabilities?.is_image_model === true ? 'Image' : ''));
}

export const DEFAULT_MODEL_GROUP_ICON = '/static/favicon.png';

export const modelGroupIconUrl = (group: ModelGroupConfig) =>
	group.icon_url
		? `/api/v1/models/group/profile/image?name=${encodeURIComponent(group.name)}`
		: DEFAULT_MODEL_GROUP_ICON;

/** Model tags determine membership; configuration supplies only ordering and icons. */
export function collectModelGroups(
	models: DisplayModel[],
	configured: ModelGroupConfig[]
): ModelGroupConfig[] {
	const preferences = new Map(configured.map((group) => [modelGroupKey(group.name), group]));
	const groups = new Map<string, ModelGroupConfig>();
	const order = new Map(configured.map((group, index) => [modelGroupKey(group.name), index]));
	for (const model of models) {
		const name = modelGroupName(model);
		const key = modelGroupKey(name);
		if (!groups.has(key)) {
			groups.set(key, { ...preferences.get(key), name });
		}
	}
	return [...groups.values()].sort((a, b) => {
		const aKey = modelGroupKey(a.name);
		const bKey = modelGroupKey(b.name);
		return (
			(order.get(aKey) ?? order.size) - (order.get(bKey) ?? order.size) ||
			(aKey < bKey ? -1 : aKey > bKey ? 1 : 0)
		);
	});
}

/** Group and sort display rows without changing model IDs or provider configuration. */
export function groupModelDirectory<T extends DisplayModel>(
	models: T[],
	groups: ModelGroupConfig[],
	modelOrder: string[] = []
): (ModelGroupConfig & { models: T[] })[] {
	const order = new Map(modelOrder.map((id, index) => [id, index]));
	const grouped = new Map(
		collectModelGroups(models, groups).map((group) => [
			modelGroupKey(group.name),
			{ ...group, models: [] as T[] }
		])
	);
	for (const model of models) grouped.get(modelGroupKey(modelGroupName(model)))!.models.push(model);
	for (const group of grouped.values()) {
		group.models.sort(
			(a, b) =>
				(order.get(a.id) ?? order.size) - (order.get(b.id) ?? order.size) ||
				(a.name ?? a.id).localeCompare(b.name ?? b.id)
		);
	}
	return [...grouped.values()];
}

/**
 * Keep saved model ids that still exist in the admin catalog, in their order.
 * An empty catalog (not loaded yet) keeps every id so nothing is dropped early.
 */
export function retainCatalogModelIds(ids: string[], catalog: { id: string }[]): string[] {
	if (catalog.length === 0) return ids;
	const known = new Set(catalog.map((model) => model.id));
	return ids.filter((id) => known.has(id));
}
