<script>
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { config } from '$lib/stores';

	onMount(() => {
		goto(
			($config?.features.enable_admin_analytics ?? true)
				? '/admin/users/analytics'
				: '/admin/users',
			{ replaceState: true }
		);
	});
</script>
