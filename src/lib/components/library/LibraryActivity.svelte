<script lang="ts">
	import { onMount } from 'svelte';
	import { libraryProcessing, type LibraryWork } from '$lib/apis/library';
	export let groupId = '';
	export let update: (jobs: LibraryWork, catalogChanged: boolean) => void | Promise<void>;
	onMount(() => {
		const controller = new AbortController();
		let timer: ReturnType<typeof setTimeout>;
		let previous: Awaited<ReturnType<typeof libraryProcessing>>;
		let pending = false;
		async function poll() {
			clearTimeout(timer);
			if (document.hidden || pending || controller.signal.aborted) return;
			pending = true;
			try {
				const snapshot = await libraryProcessing(localStorage.token, groupId, controller.signal);
				if (controller.signal.aborted) return;
				const changed = previous && (snapshot.revision !== previous.revision ||
					Object.keys(previous.items).some(id => !snapshot.items[id]));
				await update(snapshot.items, Boolean(changed));
				previous = snapshot;
			} catch { /* Resume on the next visible poll. */ }
			finally {
				pending = false;
				if (!document.hidden && !controller.signal.aborted)
					timer = setTimeout(poll, previous && Object.keys(previous.items).length ? 4000 : 15000);
			}
		}
		document.addEventListener('visibilitychange', poll);
		void poll();
		return () => { controller.abort(); clearTimeout(timer); document.removeEventListener('visibilitychange', poll); };
	});
</script>
