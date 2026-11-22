<script lang="ts">
	import { page } from '$app/stores';
	import { user } from '$lib/stores';
	import LibraryNoteOverview from '$lib/components/library/LibraryNoteOverview.svelte';
	$: group = $page.url.searchParams.get('group') ?? '';
</script>

{#key `${$user?.id}:${group}`}<LibraryNoteOverview {group} />{/key}
