<script lang="ts">
	import { page } from '$app/stores';
	import LibraryWritingTemplates from '$lib/components/library/overleaf/LibraryWritingTemplates.svelte';
</script>

<LibraryWritingTemplates
	group={$page.url.searchParams.get('group') ?? ''}
	previewId={$page.url.searchParams.get('preview') ?? ''}
/>
