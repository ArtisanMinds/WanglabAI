<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getLibraryStorage, type LibraryStorage } from '$lib/apis/library';
	import { formatFileSize } from '$lib/utils';
	import StorageUsageFooter from '$lib/components/common/StorageUsageFooter.svelte';

	export let group = '';
	export let refresh: number | object = 0;
	export let projectBytes: number | undefined = undefined;
	export let folderBytes: number | undefined = undefined;
	const i18n = getContext<Writable<I18n>>('i18n');
	const loadGroup = (id: string) => (token: string, signal: AbortSignal) => getLibraryStorage(token, id, signal);
	$: load = loadGroup(group);

	function breakdown(usage: LibraryStorage, scope: string, translate: I18n['t'], project?: number, folder?: number) {
		const rows: [string, number | null][] = [
			[scope ? 'Papers' : usage.library_counted ? 'Library folder' : 'Library folder (not counted)', usage.library_bytes],
			['Project sources', usage.writing_bytes]
		];
		if (!scope && usage.other_bytes !== null) rows.push(['Other files', usage.other_bytes]);
		rows.push(['Free space', usage.available_bytes]);
		if (project !== undefined) rows.push(['Current project', project]);
		if (folder !== undefined) rows.push(['Current folder', folder]);
		return rows.map(([label, bytes]) =>
			`<div style="display:flex;justify-content:space-between;gap:1rem"><span>${translate(label)}</span><span>${bytes === null ? translate('Unlimited') : formatFileSize(bytes)}</span></div>`
		).join('');
	}
	const makeDetails = (scope: string, translate: I18n['t'], project?: number, folder?: number) =>
		(usage: LibraryStorage) => breakdown(usage, scope, translate, project, folder);
	$: details = makeDetails(group, $i18n.t, projectBytes, folderBytes);
</script>

<StorageUsageFooter label={$i18n.t(group ? 'Shared space' : 'Workspace storage')} {load} {refresh} {details} />
