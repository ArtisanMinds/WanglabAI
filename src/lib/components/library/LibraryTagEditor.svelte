<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { toast } from 'svelte-sonner';
	import Tags from '$lib/components/common/Tags.svelte';
	import LibraryTagFilter from './LibraryTagFilter.svelte';

	const i18n = getContext<Writable<I18n>>('i18n');
	export let values: string[] = [];
	export let options: { name: string; count?: number }[] = [];
	export let disabled = false;
	export let placeholder = '';
	export let onChange: (values: string[]) => void;

	function change(next: string[]) {
		if (next.length > 100 || next.some(name => [...name].length > 100)) {
			toast.error($i18n.t('Use up to 100 tags of 100 characters each.'));
			return;
		}
		if (!disabled) onChange(next);
	}
	function add(raw: string) {
		const name = raw.trim();
		if (name && !values.includes(name)) change([...values, name]);
	}
</script>

<fieldset {disabled} class="min-w-0 space-y-2">
	<div class="max-h-28 overflow-y-auto rounded-xl bg-gray-50 px-3 py-2 dark:bg-gray-850">
		<Tags tags={values.map(name => ({ name }))} {disabled} {placeholder} allowSpaces={true}
			on:add={event => add(event.detail)} on:delete={event => change(values.filter(name => name !== event.detail))} />
	</div>
	{#if options.length}
		<LibraryTagFilter tags={options} selected={values} {disabled} label="Existing tags" onChange={change} />
	{/if}
</fieldset>
