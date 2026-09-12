<script lang="ts">
	import { fileGlyphs, fileIconForPath } from '$lib/utils/file-icons';

	export let name = '';
	export let directory = false;
	export let className = 'size-5';
	$: glyph = fileGlyphs[directory ? 'folder' : fileIconForPath(name)];
</script>

<svg class="shrink-0 {className}" viewBox={glyph.viewBox} fill="none" aria-hidden="true">
	{@html glyph.body}
</svg>
