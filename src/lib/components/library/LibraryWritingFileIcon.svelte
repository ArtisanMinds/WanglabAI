<script lang="ts">
	import { BookOpen, File, FileCode2, FileText, Image } from 'lucide-svelte';

	let { path, figure = false }: { path: string; figure?: boolean } = $props();
	const Icon = $derived(figure ? (/\.(png|jpe?g)$/i.test(path) ? Image : File) : /\.bib$/i.test(path) ? BookOpen :
		/\.(tex|sty|cls|clo|def|rtx|bbl|dtx|ins)$/i.test(path) ? FileCode2 : FileText);
</script>

<Icon size={15} class="shrink-0" aria-hidden="true" />
