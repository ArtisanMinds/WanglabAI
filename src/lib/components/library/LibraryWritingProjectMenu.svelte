<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { DropdownMenu } from 'bits-ui';
	import { Files } from 'lucide-svelte';
	import AttachmentUploadMenu from '$lib/components/common/AttachmentUploadMenu.svelte';

	export let group = '';
	export let disabled = false;
	export let templatesCurrent = false;
	export let onCreate: () => void;
	export let onFiles: (files: File[], directory: boolean) => void;

	const i18n = getContext<Writable<I18n>>('i18n');
	let menuAnchor: HTMLDivElement;
	let filePicker: HTMLInputElement;
	let directoryPicker: HTMLInputElement;
	// The mobile sidebar is a modal dialog. Its menu must stay in the dialog's top layer.
	$: portal = menuAnchor?.closest('dialog') ?? undefined;
	$: templatesHref = '/library/tex/templates' + (group ? '?' + new URLSearchParams({ group }) : '');

	function pick(picker: HTMLInputElement, directory: boolean) {
		const files = Array.from(picker.files ?? []);
		picker.value = '';
		if (files.length) onFiles(files, directory);
	}
</script>

<div bind:this={menuAnchor}>
	<AttachmentUploadMenu {disabled} {portal} triggerLabel="Add project" newFileLabel="New blank project"
		onNewFile={onCreate} onFiles={() => filePicker.click()} onFolder={() => directoryPicker.click()}>
		<svelte:fragment slot="beforeUploads" let:itemClass>
			<DropdownMenu.Item class={itemClass} href={templatesHref} aria-current={templatesCurrent ? 'location' : undefined}>
				<Files size={16} aria-hidden="true" />{$i18n.t('Create from template')}
			</DropdownMenu.Item>
		</svelte:fragment>
	</AttachmentUploadMenu>
	<input hidden type="file" accept=".tex,.zip" bind:this={filePicker} on:change={() => pick(filePicker, false)} />
	<input hidden type="file" webkitdirectory multiple bind:this={directoryPicker} on:change={() => pick(directoryPicker, true)} />
</div>
