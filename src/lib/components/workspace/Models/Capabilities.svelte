<script lang="ts">
	import { getContext } from 'svelte';
	import Checkbox from '$lib/components/common/Checkbox.svelte';

	const i18n = getContext('i18n');

	export let capabilities: {
		text?: boolean;
		vision?: boolean;
		file_upload?: boolean;
		is_image_model?: boolean;
		output_text?: boolean;
		usage?: boolean;
		citations?: boolean;
		status_updates?: boolean;
	} = {};

	$: {
		if (capabilities.output_text === undefined) {
			capabilities.output_text = capabilities.is_image_model !== true;
		}
		capabilities.usage = true;
		capabilities.status_updates = true;
		if (capabilities.is_image_model !== true) {
			capabilities.file_upload = true;
		}
	}
</script>

<div class="space-y-4 text-sm">
	<fieldset class="min-w-0">
		<legend class="mb-2 text-xs font-medium text-gray-500">{$i18n.t('Input Modalities')}</legend>
		<div class="flex flex-wrap items-center gap-4">
			{#each [['text', 'Text'], ['vision', 'Images']] as [key, label]}
				<label class="flex items-center gap-2">
					<Checkbox
						state={capabilities[key] ? 'checked' : 'unchecked'}
						ariaLabel={$i18n.t('Input Modalities') + ': ' + $i18n.t(label)}
						on:change={(event) => (capabilities[key] = event.detail === 'checked')}
					/>
					<span>{$i18n.t(label)}</span>
				</label>
			{/each}
		</div>
	</fieldset>
	<fieldset class="min-w-0">
		<legend class="mb-2 text-xs font-medium text-gray-500">{$i18n.t('Output Modalities')}</legend>
		<div class="flex flex-wrap items-center gap-4">
			{#each [['output_text', 'Text'], ['is_image_model', 'Images']] as [key, label]}
				<label class="flex items-center gap-2">
					<Checkbox
						state={capabilities[key] ? 'checked' : 'unchecked'}
						ariaLabel={$i18n.t('Output Modalities') + ': ' + $i18n.t(label)}
						on:change={(event) => (capabilities[key] = event.detail === 'checked')}
					/>
					<span>{$i18n.t(label)}</span>
				</label>
			{/each}
		</div>
	</fieldset>
</div>
