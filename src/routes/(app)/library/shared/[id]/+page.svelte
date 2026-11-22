<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { openGroupShare } from '$lib/apis/library';
	import Spinner from '$lib/components/common/Spinner.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');
	let error = '';
	onMount(() => {
		let active = true;
		const share = $page.params.id, group = $page.url.searchParams.get('group') ?? '';
		const number = Number($page.url.searchParams.get('page'));
		async function open() {
			try {
				const paper = await openGroupShare(localStorage.token, share);
				if (!active) return;
				const params = new URLSearchParams({ share, group, from: `/library/notes?group=${encodeURIComponent(group)}` });
				if (Number.isSafeInteger(number) && number > 0) params.set('page', String(number));
				await goto(`/library/papers/${encodeURIComponent(paper.id)}?${params}`, { replaceState: true });
			} catch (reason) { if (active) error = $i18n.t(reason instanceof Error ? reason.message : String(reason)); }
		}
		void open();
		return () => { active = false; };
	});
</script>
<div class="flex justify-center p-6 text-sm">{#if error}<p role="alert">{error}</p>{:else}<Spinner className="size-4" />{/if}</div>
