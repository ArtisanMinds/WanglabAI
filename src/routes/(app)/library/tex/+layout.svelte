<script lang="ts">
	import { page } from '$app/stores';
	import { user } from '$lib/stores';
	import Writing from '$lib/components/library/LibraryWriting.svelte';

	$: group = $page.url.searchParams.get('group') ?? '';
	$: templatesPage = $page.route.id === '/(app)/library/tex/templates';
	$: initialTemplate = templatesPage ? '' : $page.url.searchParams.get('template') ?? '';
</script>

{#key JSON.stringify([$user?.id, group])}
	<Writing {group} {templatesPage} {initialTemplate}>
		<slot />
	</Writing>
{/key}
