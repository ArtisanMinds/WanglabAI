<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import { isLibraryDuplicate, replacePaperPdf, type LibraryJob, type LibraryPaper } from '$lib/apis/library';

	export let paperId: string;
	export let busy = false;
	export let onReplaced: (paper: LibraryPaper & { job: LibraryJob | null; shared_previous_version: boolean }) => void | Promise<void> = () => {};
	const i18n = getContext<Writable<I18n>>('i18n');
	let input: HTMLInputElement;
	let explaining = false;
	let duplicate = false;
	let pending: File | null = null;

	export function open() { if (!busy) explaining = true; }
	async function upload(file: File, policy: 'confirm' | 'add') {
		busy = true;
		const progress = toast.loading($i18n.t('Uploading the new version…'));
		try {
			const result = await replacePaperPdf(localStorage.token, paperId, file, policy);
			toast.success($i18n.t(result.shared_previous_version
				? 'New version added. Your research groups still show the previous version; a group manager can publish this one with Update version.'
				: 'New version added'), { id: progress, duration: result.shared_previous_version ? 10000 : undefined });
			await onReplaced(result);
		} catch (reason) {
			toast.dismiss(progress);
			if (isLibraryDuplicate(reason)) { pending = file; duplicate = true; }
			else toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason)));
		} finally { busy = false; input.value = ''; }
	}
</script>

<input bind:this={input} type="file" accept="application/pdf,.pdf" class="hidden" on:change={() => { const file = input.files?.[0]; if (file) void upload(file, 'confirm'); }} />
<ConfirmDialog bind:show={explaining} title={$i18n.t('Replace PDF')} confirmLabel={$i18n.t('Choose PDF')} onConfirm={() => input.click()}>
	<div class="space-y-2 text-sm text-gray-600 dark:text-gray-300">
		<p>{$i18n.t('Use a newer PDF of this paper, such as the published version of a preprint.')}</p>
		<p>{$i18n.t('The title, tags, bookshelf, notes, paper information and conversations stay. The current PDF is kept in the version history.')}</p>
		<p class="text-xs text-gray-500">{$i18n.t('Annotations whose text is no longer at the same place are listed as from the previous version. The text is extracted again for free; the AI guide starts only after you confirm its cost.')}</p>
	</div>
</ConfirmDialog>
<ConfirmDialog bind:show={duplicate} title={$i18n.t('Already in your library')} message={$i18n.t('This PDF is already in your library.')} confirmLabel={$i18n.t('Replace anyway')}
	onConfirm={() => { if (pending) void upload(pending, 'add'); pending = null; }} on:cancel={() => pending = null} />
