<script lang="ts">
	import { getContext } from 'svelte';
	const i18n = getContext('i18n');

	import { settings } from '$lib/stores';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Switch from '$lib/components/common/Switch.svelte';
	import Cog6 from '$lib/components/icons/Cog6.svelte';
	import AddConnectionModal from '$lib/components/AddConnectionModal.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';

	export let onDelete = () => {};
	export let onSubmit = () => {};

	export let pipeline = false;

	export let url = '';
	export let key = '';
	export let config = {};

	let showConfigModal = false;
	let showDeleteConfirmDialog = false;

	const getInterfaceLabel = (apiType) => {
		switch (apiType) {
			case 'responses':
				return $i18n.t('OpenAI Responses');
			case 'anthropic':
				return $i18n.t('Claude Message');
			case 'gemini':
				return $i18n.t('Google Gemini');
			case 'mix_think':
				return $i18n.t('Mix Think');
			default:
				return $i18n.t('Chat Completions');
		}
	};

	const getRequestPath = (apiType) => {
		switch (apiType) {
			case 'responses':
				return '/v1/responses';
			case 'anthropic':
				return '/v1/messages';
			case 'gemini':
				return '/v1beta/models/{model}:generateContent';
			case 'mix_think':
				return '/v1/chat/completions';
			default:
				return '/v1/chat/completions';
		}
	};
</script>

<AddConnectionModal
	edit
	direct
	bind:show={showConfigModal}
	connection={{
		url,
		key,
		config
	}}
	onDelete={() => {
		showDeleteConfirmDialog = true;
	}}
	onSubmit={(connection) => {
		url = connection.url;
		key = connection.key;
		config = connection.config;
		onSubmit(connection);
	}}
/>

<ConfirmDialog
	bind:show={showDeleteConfirmDialog}
	on:confirm={() => {
		onDelete();
		showConfigModal = false;
	}}
/>

<div class="settings-hover-row flex w-full gap-2 items-center">
	<Tooltip
		className="w-full relative"
		content={`${url}${getRequestPath(config?.api_type ?? '')}`}
		placement="top-start"
	>
		{#if !(config?.enable ?? true)}
			<div
				class="absolute top-0 bottom-0 left-0 right-0 opacity-60 bg-white dark:bg-gray-900 z-10"
			></div>
		{/if}
		<div class="flex w-full gap-2">
			<div
				class={`w-32 shrink-0 px-2 text-[10px] font-medium tracking-normal text-center truncate rounded-md border border-gray-200 dark:border-gray-800 py-1 ${
					(config?.enable ?? true)
						? 'text-gray-700 dark:text-gray-200'
						: 'text-gray-500 dark:text-gray-400'
				}`}
			>
				{getInterfaceLabel(config?.api_type ?? '')}
			</div>
			<div class="flex-1 relative">
				<input
					class={`w-full bg-transparent ${($settings?.highContrastMode ?? false) ? '' : 'outline-hidden'} ${pipeline ? 'pr-8' : ''}`}
					placeholder={$i18n.t('API Base URL')}
					bind:value={url}
					autocomplete="off"
				/>
			</div>
		</div>
	</Tooltip>

	<div class="flex gap-1 items-center">
		<Tooltip content={$i18n.t('Configure')} className="self-start">
			<button
				aria-label={$i18n.t('Open modal to configure connection')}
				class="self-center p-1 bg-transparent hover:bg-gray-100 dark:hover:bg-gray-850 rounded-lg transition"
				on:click={() => {
					showConfigModal = true;
				}}
				type="button"
			>
				<Cog6 />
			</button>
		</Tooltip>

		<Tooltip content={(config?.enable ?? true) ? $i18n.t('Enabled') : $i18n.t('Disabled')}>
			<Switch
				bind:state={config.enable}
				on:change={() => {
					config.enable = config.enable ?? false;
					onSubmit({ url, key, config });
				}}
			/>
		</Tooltip>
	</div>
</div>
