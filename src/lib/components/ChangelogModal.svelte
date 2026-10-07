<script lang="ts">
	import { config, settings } from '$lib/stores';
	import { updateUserSettings } from '$lib/apis/users';
	import Modal from './common/Modal.svelte';
	import ChangelogContent from './ChangelogContent.svelte';
	export let show = false;
	const closeModal = async () => {
		localStorage.version = $config.version;
		settings.set({ ...$settings, version: $config.version });
		await updateUserSettings(localStorage.token, { ui: $settings });
		show = false;
	};
</script>

<Modal bind:show size="xl">
	<ChangelogContent onClose={closeModal} />
</Modal>
