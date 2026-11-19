<script lang="ts">
	import { onMount, onDestroy } from 'svelte';
	import { WEBUI_API_BASE_URL, WEBUI_BASE_URL } from '$lib/constants';

	export let className = 'size-8';
	export let src = `${WEBUI_BASE_URL}/static/favicon.png`;
	export let userId = '';
	let mounted = false;
	let authenticatedSource = '';
	let controller: AbortController | undefined;
	$: if (mounted) void loadUserImage(userId);

	async function loadUserImage(id: string) {
		controller?.abort();
		if (authenticatedSource) URL.revokeObjectURL(authenticatedSource);
		authenticatedSource = '';
		if (!id) return;
		const request = new AbortController(); controller = request;
		try {
			const response = await fetch(`${WEBUI_API_BASE_URL}/users/${encodeURIComponent(id)}/profile/image`, {
				headers: { Authorization: `Bearer ${localStorage.token}` }, signal: request.signal
			});
			if (!response.ok) return;
			const blob = await response.blob();
			if (!request.signal.aborted && blob.type.startsWith('image/')) authenticatedSource = URL.createObjectURL(blob);
		} catch { /* Keep the standard avatar when the request is unavailable. */ }
	}
	onMount(() => { mounted = true; });
	onDestroy(() => { controller?.abort(); if (authenticatedSource) URL.revokeObjectURL(authenticatedSource); });
</script>

<img
	aria-hidden="true"
	src={userId ? authenticatedSource || `${WEBUI_BASE_URL}/user.png` : src === ''
		? `${WEBUI_BASE_URL}/static/favicon.png`
		: src.startsWith(WEBUI_BASE_URL) ||
			  src.startsWith('https://www.gravatar.com/avatar/') ||
			  src.startsWith('data:') ||
			  src.startsWith('/')
			? src
			: `${WEBUI_BASE_URL}/user.png`}
	class=" {className} object-cover rounded-full"
	alt="profile"
	draggable="false"
	on:error={(event) => { const image = event.currentTarget as HTMLImageElement; if (!image.src.endsWith('/user.png')) image.src = `${WEBUI_BASE_URL}/user.png`; }}
/>
