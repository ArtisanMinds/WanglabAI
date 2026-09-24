<script lang="ts">
	import { getContext } from 'svelte';
	import { sortableList } from '$lib/actions/sortable';
	import ReorderHandle from '$lib/components/common/ReorderHandle.svelte';
	import { models, settings, config } from '$lib/stores';
	import { groupModelDirectory, modelGroupName } from '$lib/utils/model-groups';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import CheckCircle from '$lib/components/icons/CheckCircle.svelte';
	import Pin from '$lib/components/icons/Pin.svelte';
	import ArrowUturnLeft from '$lib/components/icons/ArrowUturnLeft.svelte';

	export let saveSettings: (updated?: Record<string, unknown>) => Promise<boolean>;
	const i18n = getContext('i18n');
	$: defaultModel = $settings.models?.[0] || $config?.default_models?.split(',')[0];
	$: catalog = $models.filter((model) => !model.info?.meta?.hidden);
	$: pinned = ($settings.pinnedModels ?? []).flatMap((id) => catalog.filter((model) => model.id === id));
	$: groups = groupModelDirectory(
		catalog,
		catalog.map((model) => ({ name: modelGroupName(model) })),
		[...new Set([...($settings.modelOrder ?? []), ...catalog.map((model) => model.id)])]
	).map(({ name, models: items }) => ({ name, items }));
	$: sections = [{ name: $i18n.t('Pinned'), items: pinned, pinned: true }, ...groups.map((group) => ({ ...group, pinned: false }))];
	$: visible = sections.filter((section) => section.items.length);

	function togglePin(id: string) {
		const current = $settings.pinnedModels ?? [];
		void saveSettings({ pinnedModels: current.includes(id) ? current.filter((item) => item !== id) : [...current, id] });
	}
	function saveOrder(ids: string[], pinned: boolean) {
		void saveSettings(pinned ? { pinnedModels: ids } : {
			modelOrder: [...ids, ...($settings.modelOrder ?? []).filter((id) => !ids.includes(id))]
		});
	}
	function moveModel(section, from: number, to: number) {
		const ids = section.items.map((model) => model.id);
		const [id] = ids.splice(from, 1);
		ids.splice(to, 0, id);
		saveOrder(ids, section.pinned);
	}
</script>

<div class="flex h-full min-h-0 flex-col text-sm" id="tab-models" role="tabpanel">
	<div class="flex shrink-0 items-center justify-between gap-3 pb-2">
		<h2 class="font-medium">{$i18n.t('Manage Models')}</h2>
		<IconButton label={$i18n.t('Reset model preferences')} on:click={() => saveSettings({ models: [], pinnedModels: [], modelOrder: [] })}><ArrowUturnLeft className="size-4" /></IconButton>
	</div>
	<div class="flex-1 min-h-0 overflow-y-auto pr-1">
		{#each visible as section (`${section.pinned}:${section.name}`)}
			<section class="mb-4">
				<h3 class="mb-1 grid min-h-8 grid-cols-[1.75rem_minmax(0,1fr)] items-center gap-1 px-1 text-xs font-medium text-gray-500">
					<span class="flex items-center justify-center">{#if section.pinned}<Pin className="size-4" />{:else}<img class="size-4 object-contain" src={`/api/v1/models/group/profile/image?name=${encodeURIComponent(section.name)}`} alt="" loading="lazy" />{/if}</span>
					<span>{section.name}</span>
				</h3>
				<div use:sortableList={{ move: (from, to) => moveModel(section, from, to) }}>
					{#each section.items as model, index (model.id)}
						<div data-sort-item data-model-id={model.id} class="group flex min-h-10 min-w-0 items-center gap-1 rounded-lg px-1 py-1 hover:bg-gray-50 dark:hover:bg-gray-850">
							<ReorderHandle name={model.name} {index} count={section.items.length} onMove={(from, to) => moveModel(section, from, to)} />
							<span class="min-w-0 flex-1 truncate" title={model.name}>{model.name}</span>
							<IconButton className={defaultModel === model.id ? '!text-emerald-600 dark:!text-emerald-400' : '!text-gray-400 hover:!text-gray-800 dark:!text-gray-500 dark:hover:!text-gray-200'} label={$i18n.t(defaultModel === model.id ? 'Default model' : 'Set as default model')} aria-pressed={defaultModel === model.id} on:click={() => saveSettings({ models: [model.id] })}>
								<CheckCircle className="size-4" />
							</IconButton>
							<IconButton className={($settings.pinnedModels ?? []).includes(model.id) ? '!text-gray-900 dark:!text-gray-100' : '!text-gray-400 hover:!text-gray-800 dark:!text-gray-500 dark:hover:!text-gray-200'} label={$i18n.t(($settings.pinnedModels ?? []).includes(model.id) ? 'Unpin model' : 'Pin model')} aria-pressed={($settings.pinnedModels ?? []).includes(model.id)} on:click={() => togglePin(model.id)}>
								<Pin className="size-4" />
							</IconButton>
						</div>
					{/each}
				</div>
			</section>
		{/each}
		{#if !visible.length}<p class="py-8 text-center text-gray-500">{$i18n.t('No results found')}</p>{/if}
	</div>
</div>
