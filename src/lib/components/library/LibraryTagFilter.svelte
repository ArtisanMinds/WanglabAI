<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import MultiSelect from '$lib/components/common/MultiSelect.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let tags: { name: string; count?: number }[] = [];
	export let selected: string[] = [];
	export let label = 'Tags';
	export let className = '';
	export let disabled = false;
	export let onChange: (selected: string[]) => void = () => {};
	let options: { value: string; label: string; count?: number }[];
	$: options = [...new Map(tags.map(tag => [tag.name, tag])).values(),
		...selected.filter(name => !tags.some(tag => tag.name === name)).map(name => ({ name }))]
		.map((tag: { name: string; count?: number }) => ({ value: tag.name, label: tag.name, count: tag.count }));
</script>

<MultiSelect value={selected} controlled={true} {disabled} {options} searchEnabled={true} clearable={true}
	ariaLabel={$i18n.t(label)} placeholder={$i18n.t(label)} searchPlaceholder={$i18n.t('Search tags')}
	summary={selected.length ? `${$i18n.t(label)} · ${selected.length}` : ''} contentClassName="[&_button]:text-xs [&_input]:text-xs"
	className={`h-7 min-w-0 rounded-lg bg-gray-50 px-2.5 text-xs hover:bg-gray-100 disabled:opacity-50 dark:bg-gray-850 dark:hover:bg-gray-800 ${className}`}
	on:change={(event) => onChange(event.detail)} />
