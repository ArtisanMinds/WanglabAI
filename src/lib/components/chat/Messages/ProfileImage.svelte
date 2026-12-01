<script context="module" lang="ts">
	import { WEBUI_API_BASE_URL, WEBUI_BASE_URL } from '$lib/constants';

	// A list shows the same few people on many rows: every mounted avatar of one user shares a
	// single request and object URL, released when the last of them unmounts.
	type SharedImage = { source: Promise<string>; controller: AbortController; users: number };
	const sharedImages = new Map<string, SharedImage>();

	async function fetchUserImage(id: string, signal: AbortSignal) {
		try {
			const response = await fetch(`${WEBUI_API_BASE_URL}/users/${encodeURIComponent(id)}/profile/image`, {
				headers: { Authorization: `Bearer ${localStorage.token}` }, signal
			});
			if (!response.ok) return '';
			const blob = await response.blob();
			return !signal.aborted && blob.type.startsWith('image/') ? URL.createObjectURL(blob) : '';
		} catch { return ''; /* Keep the standard avatar when the request is unavailable. */ }
	}

	function acquireUserImage(id: string) {
		let shared = sharedImages.get(id);
		if (!shared) {
			const controller = new AbortController();
			shared = { source: fetchUserImage(id, controller.signal), controller, users: 0 };
			sharedImages.set(id, shared);
		}
		shared.users += 1;
		return shared.source;
	}

	function releaseUserImage(id: string) {
		const shared = sharedImages.get(id);
		if (!shared || --shared.users > 0) return;
		sharedImages.delete(id);
		shared.controller.abort();
		void shared.source.then((source) => { if (source) URL.revokeObjectURL(source); });
	}
</script>

<script lang="ts">
	import { onMount, onDestroy } from 'svelte';

	export let className = 'size-8';
	export let src = `${WEBUI_BASE_URL}/static/favicon.png`;
	export let userId = '';
	let mounted = false;
	let authenticatedSource = '';
	let acquired = '';
	$: if (mounted) void loadUserImage(userId);

	async function loadUserImage(id: string) {
		if (id === acquired) return;
		if (acquired) releaseUserImage(acquired);
		acquired = id;
		authenticatedSource = '';
		if (!id) return;
		const source = await acquireUserImage(id);
		if (acquired === id) authenticatedSource = source;
	}
	onMount(() => { mounted = true; });
	onDestroy(() => { if (acquired) releaseUserImage(acquired); acquired = ''; });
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
