<script lang="ts">
	import { page } from '$app/stores';
	import LibraryReader from '$lib/components/library/LibraryReader.svelte';
	$: requestedPage = Number($page.url.searchParams.get('page'));
	$: initialPage = Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : undefined;
	$: supplementId = $page.url.searchParams.get('supplement');
	$: supplementPage = Number($page.url.searchParams.get('supplementPage'));
	$: initialSupplement = supplementId ? { id: supplementId, page: Number.isSafeInteger(supplementPage) && supplementPage > 0 ? supplementPage : undefined } : null;
</script>
{#key `${$page.params.id}:${$page.url.searchParams.get('share') ?? ''}:${$page.url.searchParams.get('panel') ?? ''}:${$page.url.searchParams.get('note') ?? ''}:${supplementId ?? ''}:${supplementPage}`}
	<LibraryReader paperId={$page.params.id} {initialPage} {initialSupplement} initialPanel={$page.url.searchParams.get('panel')} initialNoteId={$page.url.searchParams.get('note')}
		originGroup={$page.url.searchParams.get('group') ?? ''} originShare={$page.url.searchParams.get('share') ?? ''} returnTo={$page.url.searchParams.get('from') ?? ''} />
{/key}
