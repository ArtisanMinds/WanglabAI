<script lang="ts">
	import { Clapperboard } from 'lucide-svelte';

	export let className = 'size-4';
	export let strokeWidth = '1.5';
</script>

<Clapperboard class={className} {strokeWidth} aria-hidden="true" />
