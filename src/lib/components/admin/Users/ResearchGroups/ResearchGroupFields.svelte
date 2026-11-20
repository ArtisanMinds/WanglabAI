<script lang="ts">
	import { getContext } from 'svelte';

	export let name: string;
	export let section: string;
	export let description: string;

	const i18n = getContext<any>('i18n');
	const field = 'mt-1 w-full rounded-lg bg-gray-50 px-2.5 py-1.5 text-sm text-gray-900 outline-none dark:bg-gray-850 dark:text-white';
</script>

<label class="text-xs text-gray-500">{$i18n.t('Research group name')}
	<input class={field} bind:value={name} maxlength="200" required />
</label>
<label class="text-xs text-gray-500">{$i18n.t('Research group section')} · {$i18n.t('Optional')}
	<input class={field} bind:value={section} maxlength="80" placeholder={$i18n.t('e.g. Human Factors')} />
	<span class="mt-1 block">{$i18n.t('Groups with the same category appear together in the library sidebar. Use Chinese or English, up to 80 characters.')}</span>
</label>
<label class="text-xs text-gray-500">{$i18n.t('Research group description')} · {$i18n.t('Optional')}
	<textarea class="{field} resize-none" rows="3" bind:value={description} maxlength="4000" placeholder={$i18n.t('Briefly describe the group’s research interests.')}></textarea>
	<span class="mt-1 block">{$i18n.t('Shown below the group name. Up to 4,000 characters.')}</span>
</label>
