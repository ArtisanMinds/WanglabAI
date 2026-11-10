<script lang="ts">
	import { getContext } from 'svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import { DEFAULT_MODEL_GROUP_ICON, modelGroupKey, type ModelGroupConfig } from '$lib/utils/model-groups';

	const i18n = getContext('i18n');
	export let groups: ModelGroupConfig[] = [];
	export let renames: Record<string, string> = {};
	export let config: { default_multiplier: string; groups: Record<string, string>; web_tools: {
		connection_ref: string; search: { enabled: boolean }; fetch: { enabled: boolean };
	} };

	const billingKey = (name: string) => modelGroupKey(
		Object.entries(renames).find(([, target]) => target === name)?.[0] ?? name
	);
	const update = (key: string | null, event: Event) => {
		const value = (event.currentTarget as HTMLInputElement).value;
		config = key === null
			? { ...config, default_multiplier: value }
			: { ...config, groups: { ...config.groups, [key]: value } };
	};
</script>

<div class="divide-y divide-gray-100 dark:divide-gray-800 pr-1" data-billing-groups>
	<div class="flex items-center justify-between gap-3 py-3">
		<Tooltip content={$i18n.t('Groups without a saved multiplier use this value.')} className="min-w-0">
			<label for="billing-default" class="text-sm font-medium">{$i18n.t('Default multiplier')}</label>
		</Tooltip>
		<div class="flex shrink-0 items-center gap-2 text-sm">
			<span class="text-gray-500" aria-hidden="true">×</span>
			<input id="billing-default" type="number" min="0.0001" max="100" step="0.0001" required
				class="w-24 rounded-lg bg-gray-50 dark:bg-gray-850 px-3 py-1.5 text-right tabular-nums outline-hidden"
				value={config.default_multiplier} on:input={(event) => update(null, event)} />
		</div>
	</div>
	{#each groups as group (group.name)}
		<div class="flex items-center justify-between gap-3 py-2.5">
			<label for={`billing-${modelGroupKey(group.name)}`} class="flex min-w-0 items-center gap-2 text-sm">
				<img src={group.icon_url || DEFAULT_MODEL_GROUP_ICON} class="size-6 shrink-0 rounded-md object-contain" alt="" />
				<span class="truncate" title={group.name}>{group.name}</span>
			</label>
			<div class="flex shrink-0 items-center gap-2 text-sm">
				<span class="text-gray-500" aria-hidden="true">×</span>
				<input id={`billing-${modelGroupKey(group.name)}`} type="number" min="0.0001" max="100" step="0.0001" required
					class="w-24 rounded-lg bg-gray-50 dark:bg-gray-850 px-3 py-1.5 text-right tabular-nums outline-hidden"
					value={config.groups[billingKey(group.name)] ?? config.default_multiplier}
					on:input={(event) => update(billingKey(group.name), event)} />
			</div>
		</div>
	{/each}
	<div class="flex items-center justify-between gap-3 py-2.5" data-web-tool-multiplier>
		<div class="flex min-w-0 items-center gap-2 text-sm">
			<Search className="size-6 shrink-0" />
			<span>Web_tool</span>
		</div>
		<div class="flex shrink-0 items-center gap-2 text-sm">
			<span class="text-gray-500" aria-hidden="true">×</span>
			<output aria-label="Web_tool ×1.00"
				class="w-24 rounded-lg bg-gray-50 dark:bg-gray-850 px-3 py-1.5 text-right tabular-nums">1.00</output>
		</div>
	</div>
</div>
