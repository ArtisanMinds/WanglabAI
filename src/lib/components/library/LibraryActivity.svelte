<script lang="ts">
	import { onMount } from 'svelte';
	import { libraryProcessing, type LibraryWork } from '$lib/apis/library';
	export let groupId = '';
	/** `activeTasks`: the account's running or queued tasks, reported for the personal library. */
	export let update: (jobs: LibraryWork, catalogChanged: boolean, activeTasks: number) => void | Promise<void>;
	let refresh = () => {};
	export function refreshNow() { refresh(); }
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
					Object.entries(previous.items).some(([id, job]) => !snapshot.items[id]
						|| (job.status !== 'failed' && snapshot.items[id].status === 'failed')));
				await update(snapshot.items, Boolean(changed), snapshot.active_tasks ?? 0);
				previous = snapshot;
			} catch { /* Resume on the next visible poll. */ }
			finally {
				pending = false;
				if (!document.hidden && !controller.signal.aborted)
					timer = setTimeout(poll, previous && (previous.active_tasks || Object.values(previous.items).some(job => job.status !== 'failed')) ? 4000 : 15000);
			}
		}
		document.addEventListener('visibilitychange', poll);
		refresh = poll;
		void poll();
		return () => { controller.abort(); clearTimeout(timer); document.removeEventListener('visibilitychange', poll); };
	});
</script>
