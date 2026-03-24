<script lang="ts">
	import { getContext } from 'svelte';
	import Checkbox from '$lib/components/common/Checkbox.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import { marked } from 'marked';

	const i18n = getContext('i18n');

	const capabilityLabels = {
		text: {
			label: $i18n.t('Text'),
			description: $i18n.t('Supports text conversation')
		},
		vision: {
			label: $i18n.t('Vision'),
			description: $i18n.t('Supports image input')
		},
		file_upload: {
			label: $i18n.t('File'),
			description: $i18n.t('Supports file input')
		},
		is_image_model: {
			label: $i18n.t('Image Generation'),
			description: $i18n.t('Supports image generation')
		},
		web_search: {
			label: $i18n.t('Web Search'),
			description: $i18n.t('Supports web search')
		},
		code_interpreter: {
			label: $i18n.t('Code Interpreter'),
			description: $i18n.t('Supports code execution')
		},
		citations: {
			label: $i18n.t('Citations'),
			description: $i18n.t('Displays citations in the response')
		}
	};

	// Always-on capabilities, hidden from UI
	const alwaysOnCapabilities = ['usage', 'status_updates', 'builtin_tools'];

	export let capabilities: {
		text?: boolean;
		vision?: boolean;
		file_upload?: boolean;
		web_search?: boolean;
		is_image_model?: boolean;
		code_interpreter?: boolean;
		usage?: boolean;
		citations?: boolean;
		status_updates?: boolean;
		builtin_tools?: boolean;
	} = {};

	// Force always-on capabilities to true
	$: {
		for (const cap of alwaysOnCapabilities) {
			capabilities[cap] = true;
		}
	}

	$: visibleCapabilities = Object.keys(capabilityLabels);
</script>

<div>
	<div class="flex w-full justify-between mb-1">
		<div class=" self-center text-xs font-medium text-gray-500">{$i18n.t('Capabilities')}</div>
	</div>
	<div class="flex items-center mt-2 flex-wrap">
		{#each visibleCapabilities as capability}
			<div class=" flex items-center gap-2 mr-3">
				<Checkbox
					state={capabilities[capability] ? 'checked' : 'unchecked'}
					on:change={(e) => {
						capabilities[capability] = e.detail === 'checked';
					}}
				/>

				<div class=" py-0.5 text-sm capitalize">
					<Tooltip content={marked.parse(capabilityLabels[capability].description)}>
						{$i18n.t(capabilityLabels[capability].label)}
					</Tooltip>
				</div>
			</div>
		{/each}
	</div>
</div>
