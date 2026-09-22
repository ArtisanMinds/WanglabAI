<script lang="ts">
	import { getContext } from 'svelte';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';

	export let show = false;
	export let defaults = false;
	export let onConfirm: () => void | Promise<void> = () => {};
	const i18n: Writable<I18n> = getContext('i18n');
</script>

<ConfirmDialog
	bind:show
	title={$i18n.t('Enable full access?')}
	message={$i18n.t(defaults
		? 'New conversations will let the model run commands and read or write files in your isolated runtime without asking each time. Existing conversations keep their permissions.'
		: 'The model will be able to run commands and read or write files in this conversation\'s isolated runtime without asking each time. Switching permissions closes this conversation\'s terminals and stops their background tasks. Files and conversation history are kept.')}
	acknowledgeLabel={$i18n.t('I understand the risks and want to continue')}
	confirmLabel={$i18n.t('Enable full access')}
	{onConfirm}
	on:cancel
/>
