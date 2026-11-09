<script lang="ts">
	import { getContext } from 'svelte';
	import Checkbox from '$lib/components/common/Checkbox.svelte';
	import GlobeAlt from '$lib/components/icons/GlobeAlt.svelte';

	const i18n = getContext('i18n');

	export let capabilities: {
		text?: boolean;
		vision?: boolean;
		file_upload?: boolean;
		web_fetch?: boolean;
		is_image_model?: boolean;
		output_text?: boolean;
		usage?: boolean;
		citations?: boolean;
		status_updates?: boolean;
		image_quality_selection?: boolean;
		image_aspect_ratio_selection?: boolean;
		image_resolutions?: string[];
	} = {};

	$: {
		capabilities.web_fetch ??= true;
		capabilities.image_quality_selection ??= true;
		capabilities.image_aspect_ratio_selection ??= true;
		capabilities.image_resolutions ??= ['1K'];
		if (capabilities.output_text === undefined) {
			capabilities.output_text = capabilities.is_image_model !== true;
		}
		capabilities.usage = true;
		capabilities.status_updates = true;
		if (capabilities.is_image_model !== true) {
			capabilities.file_upload = true;
		}
	}

	const imageResolutions = ['1K', '2K', '4K'];
	$: selectedImageResolutions = capabilities.image_resolutions ?? ['1K'];

	const setImageResolution = (resolution: string, checked: boolean) => {
		capabilities.image_resolutions = imageResolutions.filter((value) =>
			value === resolution ? checked : selectedImageResolutions.includes(value)
		);
	};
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
	<fieldset class="min-w-0">
		<legend class="mb-2 text-xs font-medium text-gray-500">{$i18n.t('Capabilities')}</legend>
		<label class="inline-flex items-center gap-2">
			<Checkbox
				state={capabilities.web_fetch ? 'checked' : 'unchecked'}
				ariaLabel={$i18n.t('Web fetch')}
				on:change={(event) => (capabilities.web_fetch = event.detail === 'checked')}
			/>
			<GlobeAlt className="size-4" />
			<span>{$i18n.t('Web fetch')}</span>
		</label>
	</fieldset>
	<fieldset class="min-w-0">
		<legend class="mb-2 text-xs font-medium text-gray-500">{$i18n.t('Image Options')}</legend>
		<div class="flex flex-wrap items-center gap-4">
			{#each [['image_quality_selection', 'Selectable Quality'], ['image_aspect_ratio_selection', 'Selectable Aspect Ratio']] as [key, label]}
				<label class="flex items-center gap-2" class:opacity-50={!capabilities.is_image_model}>
					<Checkbox
						state={capabilities[key] ? 'checked' : 'unchecked'}
						disabled={!capabilities.is_image_model}
						disabledClassName="cursor-not-allowed"
						ariaLabel={$i18n.t(label)}
						on:change={(event) => (capabilities[key] = event.detail === 'checked')}
					/>
					<span>{$i18n.t(label)}</span>
				</label>
			{/each}
		</div>
		<div class="mt-3 flex flex-wrap items-center gap-4" class:opacity-50={!capabilities.is_image_model || !capabilities.image_quality_selection}>
			{#each imageResolutions as resolution}
				<label class="flex items-center gap-2">
					<Checkbox
						state={selectedImageResolutions.includes(resolution) ? 'checked' : 'unchecked'}
						disabled={!capabilities.is_image_model || !capabilities.image_quality_selection}
						disabledClassName="cursor-not-allowed"
						ariaLabel={$i18n.t('Image Quality') + ': ' + resolution}
						on:change={(event) => setImageResolution(resolution, event.detail === 'checked')}
					/>
					<span>{resolution}</span>
				</label>
			{/each}
		</div>
	</fieldset>
</div>
