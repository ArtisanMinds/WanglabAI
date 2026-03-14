<script lang="ts">
	import Tooltip from '../../common/Tooltip.svelte';
	import { formatTokenCount } from '$lib/utils/tokenEstimation';

	export let usedTokens: number = 0;
	export let maxTokens: number = 128000;
	export let recommendedTokens: number = 64000;

	$: percentage = maxTokens > 0 ? Math.min(100, (usedTokens / maxTokens) * 100) : 0;
	$: recommendedPercentage = maxTokens > 0 ? (recommendedTokens / maxTokens) * 100 : 50;

	// SVG arc: radius=12, circumference=2*PI*12
	$: circumference = 2 * Math.PI * 12;
	$: dashOffset = circumference * (1 - percentage / 100);

	// Color: gray when within recommended, yellow approaching, red over 90%
	$: color =
		percentage > 90
			? '#ef4444'
			: percentage > recommendedPercentage
				? '#f59e0b'
				: '#9ca3af';

	$: tooltipText = `${Math.round(percentage)}% 已用（剩余 ${Math.round(100 - percentage)}%）<br/>已用 ${formatTokenCount(usedTokens)} 标记，共 ${formatTokenCount(maxTokens)}，建议 ${formatTokenCount(recommendedTokens)} 以内`;
</script>

<Tooltip content={tooltipText} allowHTML={true}>
	<div class="relative flex items-center justify-center p-1.5 self-center mr-0.5 cursor-default">
		<svg class="size-5 -rotate-90" viewBox="0 0 28 28">
			<!-- Background circle (empty arc) -->
			<circle
				cx="14"
				cy="14"
				r="12"
				fill="none"
				stroke="currentColor"
				stroke-width="2"
				class="text-gray-200 dark:text-gray-600"
			/>
			<!-- Filled arc (used portion) -->
			{#if percentage > 0}
				<circle
					cx="14"
					cy="14"
					r="12"
					fill="none"
					stroke={color}
					stroke-width="2.5"
					stroke-dasharray={circumference}
					stroke-dashoffset={dashOffset}
					stroke-linecap="round"
				/>
			{/if}
		</svg>
	</div>
</Tooltip>
