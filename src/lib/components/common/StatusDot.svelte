<script lang="ts">
	export let label: string;
	export let failed = false;
</script>

<span class="flex size-3 items-center justify-center">
	<span class="inline-flex size-2 rounded-full {failed ? 'bg-red-500' : 'bg-blue-500'}"
		role="img" aria-label={label} title={label}></span>
</span>
