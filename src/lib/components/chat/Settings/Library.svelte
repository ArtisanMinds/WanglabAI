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
	let loading = true;
	let saving = false;
	onMount(async () => {
		try { enabled = (await getLibrarySettings(localStorage.token)).enabled !== false; }
		catch (error) { toast.error(String(error)); }
		finally { loading = false; }
	});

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
	<LibraryModelSettings embedded />
</div>
