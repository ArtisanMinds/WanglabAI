<script lang="ts">
	import { page } from '$app/stores';
	import LibraryReader from '$lib/components/library/LibraryReader.svelte';
	$: requestedPage = Number($page.url.searchParams.get('page'));
	$: initialPage = Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : undefined;
</script>
{#key `${$page.params.id}:${$page.url.searchParams.get('share') ?? ''}:${$page.url.searchParams.get('panel') ?? ''}`}<LibraryReader paperId={$page.params.id} {initialPage} initialPanel={$page.url.searchParams.get('panel')} originGroup={$page.url.searchParams.get('group') ?? ''} originShare={$page.url.searchParams.get('share') ?? ''} returnTo={$page.url.searchParams.get('from') ?? ''} />{/key}
