<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getLibraryStorage, type LibraryFolder, type LibraryGroup, type LibraryStorage } from '$lib/apis/library';
	import { formatFileSize } from '$lib/utils';
	import StorageUsageFooter from '$lib/components/common/StorageUsageFooter.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';

	export let group: LibraryGroup | null = null;
	export let folders: LibraryFolder[] = [];
	const i18n = getContext<Writable<I18n>>('i18n');
	let usage: LibraryStorage | null = null;
	let failed = false;
	let mounted = false;
	let controller: AbortController | undefined;
	onMount(() => { mounted = true; });
	onDestroy(() => controller?.abort());
	$: if (mounted) void load(group, folders);
	async function load(currentGroup: LibraryGroup | null, currentFolders: LibraryFolder[]) {
		controller?.abort();
		failed = false;
		if (currentGroup || !currentFolders.some(folder => folder.is_default)) { usage = null; return; }
		const current = new AbortController();
		controller = current;
		try {
			const result = await getLibraryStorage(localStorage.token, current.signal);
			if (!current.signal.aborted) usage = result;
		} catch {
			if (!current.signal.aborted) { usage = null; failed = true; }
		}
	}
	$: quota = group?.storage_limit ?? usage?.quota_bytes ?? 0;
	$: used = group ? group.storage_used ?? 0 : usage ? (usage.library_counted === false ? 0 : usage.library_bytes) + usage.other_bytes : null;
	$: available = group ? Math.max(0, quota - (used ?? 0)) : usage?.available_bytes ?? null;
	// Tooltip content is HTML text; the rows are plain labels and sizes.
	$: breakdownText = usage ? [[usage.library_counted === false ? 'Library folder (not counted)' : 'Library folder', usage.library_bytes], ['Other files', usage.other_bytes], ['Free space', usage.available_bytes]]
		.map(([label, bytes]) => `<div style="display:flex;justify-content:space-between;gap:1rem"><span>${$i18n.t(String(label))}</span><span>${bytes === null ? $i18n.t('Unlimited') : formatFileSize(Number(bytes))}</span></div>`).join('') : '';
</script>

<Tooltip content={group || !usage ? '' : breakdownText} placement="top-start" className="block shrink-0">
	<StorageUsageFooter label={$i18n.t(group ? 'Shared space' : 'Storage')} {used} {quota} {available} {failed} retry={() => load(group, folders)} />
</Tooltip>
