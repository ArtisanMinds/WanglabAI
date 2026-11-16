<script lang="ts">
	import { page } from '$app/stores';
	import LibraryReader from '$lib/components/library/LibraryReader.svelte';
	$: requestedPage = Number($page.url.searchParams.get('page'));
	$: initialPage = Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : undefined;
</script>
{#key $page.params.id}<LibraryReader paperId={$page.params.id} {initialPage} />{/key}
