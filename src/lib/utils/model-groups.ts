export type ModelGroupConfig = { name: string; icon_url?: string | null };

type DisplayModel = {
	id: string;
	name?: string;
	tags?: { name: string }[];
	meta?: { tags?: { name: string }[]; capabilities?: { is_image_model?: boolean } };
	info?: { meta?: { tags?: { name: string }[]; capabilities?: { is_image_model?: boolean } } };
};

export const normalizeModelGroup = (value: string) =>
	value.normalize('NFKC').replace(/\s+/gu, ' ').trim() || 'Default';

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

/** Preserve configured order and collect every administrator group, including Default. */
export function collectModelGroups(
	models: DisplayModel[],
	configured: ModelGroupConfig[]
): ModelGroupConfig[] {
	const groups = new Map(configured.map((group) => [modelGroupKey(group.name), { ...group }]));
	const order = new Map(configured.map((group, index) => [modelGroupKey(group.name), index]));
	for (const model of models) {
		const name = modelGroupName(model);
		const key = modelGroupKey(name);
		if (!groups.has(key)) {
			groups.set(key, { name });
		}
	}
	if (!groups.has('default')) groups.set('default', { name: 'Default' });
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
