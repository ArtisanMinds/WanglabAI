<script lang="ts">
	export let className = 'w-4 h-4';
	export let strokeWidth = '1.8';
</script>

<svg
	aria-hidden="true"
	xmlns="http://www.w3.org/2000/svg"
	fill="none"
	viewBox="0 0 24 24"
	stroke-width={strokeWidth}
	stroke="currentColor"
	class={className}
>
	<circle cx="6" cy="5" r="2.25" />
	<circle cx="18" cy="5" r="2.25" />
	<circle cx="12" cy="19" r="2.25" />
	<path
		stroke-linecap="round"
		stroke-linejoin="round"
		d="M6 7.25V9a3 3 0 0 0 3 3h6a3 3 0 0 0 3-3V7.25M12 12v4.75"
	/>
</svg>
