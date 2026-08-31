export type ModelCatalogEntry = {
	id: string;
	name: string;
	tags?: readonly { name: string }[];
};

export type ModelSelectorItem<T extends ModelCatalogEntry = ModelCatalogEntry> = {
	value: string;
	label: string;
	model: T;
};

export const buildModelSelectorItems = <T extends ModelCatalogEntry>(
	models: readonly T[]
): ModelSelectorItem<T>[] =>
	models.map((model) => ({
		value: model.id,
		label: model.name,
		model
	}));
