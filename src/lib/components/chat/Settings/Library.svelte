<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { config, folders } from '$lib/stores';
	import { getFolders } from '$lib/apis/folders';
	import { getLibrarySettings, saveLibrarySettings } from '$lib/apis/library';
	import SettingRow from '$lib/components/common/SettingRow.svelte';
	import SettingLabel from '$lib/components/common/SettingLabel.svelte';
	import Switch from '$lib/components/common/Switch.svelte';
	import LibraryModelSettings from '$lib/components/library/LibraryModelSettings.svelte';

	const i18n = getContext('i18n');
	let enabled = $config?.features?.library_visible !== false;
	let folderVisible = true;
	let loading = true;
	let saving = false;
	onMount(async () => {
		try {
			const settings = await getLibrarySettings(localStorage.token);
			enabled = settings.enabled !== false; folderVisible = settings.folder_visible !== false;
		}
		catch (error) { toast.error(String(error)); }
		finally { loading = false; }
	});
	// The Library folder is kept when hidden; it just leaves the folder list and the storage quota.
	async function toggleFolder() {
		saving = true;
		try {
			folderVisible = (await saveLibrarySettings(localStorage.token, { folder_visible: folderVisible })).folder_visible !== false;
			folders.set(await getFolders(localStorage.token));
		} catch (error) {
			folderVisible = !folderVisible;
			toast.error(String(error));
		} finally { saving = false; }
	}

	async function toggle() {
		saving = true;
		try {
			const saved = await saveLibrarySettings(localStorage.token, { enabled });
			enabled = saved.enabled !== false;
			config.update((value) => value ? { ...value, features: { ...value.features, library_visible: enabled } } : value);
			folders.set(await getFolders(localStorage.token));
		} catch (error) {
			enabled = $config?.features?.library_visible !== false;
			toast.error(String(error));
		} finally { saving = false; }
	}
</script>

<div id="tab-library" role="tabpanel" class="h-full min-h-0 overflow-y-auto pb-4 text-sm">
	<SettingRow className="mb-3">
		<SettingLabel id="library-visible-label" htmlFor="library-visible" label={$i18n.t('Show Library in sidebar')} description={$i18n.t('Library folder and papers remain saved when hidden.')} />
		<Switch id="library-visible" ariaLabelledbyId="library-visible-label" bind:state={enabled} disabled={loading || saving} on:change={toggle} />
	</SettingRow>
	<SettingRow className="mb-3">
		<SettingLabel id="library-folder-label" htmlFor="library-folder" label={$i18n.t('Show Library folder')} description={$i18n.t('When hidden, the Library folder no longer counts toward your storage. Its files are kept.')} />
		<Switch id="library-folder" ariaLabelledbyId="library-folder-label" bind:state={folderVisible} disabled={loading || saving} on:change={toggleFolder} />
	</SettingRow>
	<LibraryModelSettings embedded />
</div>
