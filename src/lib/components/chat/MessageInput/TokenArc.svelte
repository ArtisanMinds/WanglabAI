<script lang="ts">
	import { getContext } from 'svelte';
	import Tooltip from '../../common/Tooltip.svelte';
	import { formatTokenCount } from '$lib/utils/tokenEstimation';

	const i18n = getContext('i18n');

	export let usedTokens: number = 0;
	export let maxTokens: number = 128000;
	export let recommendedTokens: number = 64000;

	$: percentage = maxTokens > 0 ? Math.min(100, (usedTokens / maxTokens) * 100) : 0;
	$: recommendedPercentage = maxTokens > 0 ? (recommendedTokens / maxTokens) * 100 : 50;
	$: usedPercentageLabel = `${Math.round(percentage)}`;
	$: remainingPercentageLabel = `${Math.max(0, 100 - Math.round(percentage))}`;
	$: usedTokensLabel = formatTooltipTokenCount(usedTokens);
	$: recommendedTokensLabel = formatTooltipTokenCount(recommendedTokens);

	const arcStrokeWidth = 4;
	const arcRadius = 11;

	// Keep the outer diameter unchanged by increasing stroke inward.
	$: circumference = 2 * Math.PI * arcRadius;
	$: dashOffset = circumference * (1 - percentage / 100);

	// Color: gray when within recommended, yellow approaching, red over 90%
	$: color =
		percentage > 90
			? '#ef4444'
			: percentage > recommendedPercentage
				? '#f59e0b'
				: '#9ca3af';

	const formatTooltipTokenCount = (tokens: number): string =>
		formatTokenCount(tokens).replace(/(\d)([A-Za-z])$/, '$1 $2');

	$: tooltipText = `
		<div class="token-arc-tooltip">
			<div class="token-arc-tooltip__row">
				<span class="token-arc-tooltip__group">
					<span class="token-arc-tooltip__number token-arc-tooltip__number--percent">${usedPercentageLabel}</span>
					<span class="token-arc-tooltip__suffix">%</span>
					<span class="token-arc-tooltip__label">${$i18n.t('used')}</span>
				</span>
				<span class="token-arc-tooltip__divider">|</span>
				<span class="token-arc-tooltip__group">
					<span class="token-arc-tooltip__number token-arc-tooltip__number--percent">${remainingPercentageLabel}</span>
					<span class="token-arc-tooltip__suffix">%</span>
					<span class="token-arc-tooltip__label">${$i18n.t('remaining')}</span>
				</span>
			</div>
			<div class="token-arc-tooltip__row">
				<span class="token-arc-tooltip__label">${$i18n.t('used')}</span>
				<span class="token-arc-tooltip__number token-arc-tooltip__number--tokens">${usedTokensLabel}</span>
				<span class="token-arc-tooltip__label">${$i18n.t('context token unit')}</span>
				<span class="token-arc-tooltip__comma">${$i18n.t('context token separator')}</span>
				<span class="token-arc-tooltip__label">${$i18n.t('context token target prefix')}</span>
				<span class="token-arc-tooltip__number token-arc-tooltip__number--tokens">${recommendedTokensLabel}</span>
			</div>
		</div>
	`;
</script>

<Tooltip content={tooltipText} allowHTML={true}>
	<div class="relative flex items-center justify-center p-1.5 self-center mr-0.5 cursor-default">
		<svg class="size-5 -rotate-90" viewBox="0 0 28 28">
			<!-- Background circle (empty arc) -->
				<circle
					cx="14"
					cy="14"
					r={arcRadius}
					fill="none"
					stroke="currentColor"
					stroke-width={arcStrokeWidth}
					class="text-gray-200 dark:text-gray-600"
				/>
			<!-- Filled arc (used portion) -->
			{#if percentage > 0}
					<circle
						cx="14"
						cy="14"
						r={arcRadius}
						fill="none"
						stroke={color}
						stroke-width={arcStrokeWidth}
						stroke-dasharray={circumference}
						stroke-dashoffset={dashOffset}
						stroke-linecap="round"
				/>
			{/if}
		</svg>
	</div>
</Tooltip>

<style>
	:global(.token-arc-tooltip) {
		display: flex;
		flex-direction: column;
		gap: 0.3rem;
		white-space: nowrap;
	}

	:global(.token-arc-tooltip__row) {
		display: flex;
		align-items: center;
		gap: 0.4rem;
	}

	:global(.token-arc-tooltip__group) {
		display: inline-flex;
		align-items: center;
		gap: 0.18rem;
	}

	:global(.token-arc-tooltip__number) {
		display: inline-block;
		text-align: right;
		font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono',
			'Courier New', monospace;
		font-variant-numeric: tabular-nums;
	}

	:global(.token-arc-tooltip__number--percent) {
		width: 3ch;
	}

	:global(.token-arc-tooltip__number--tokens) {
		width: 6ch;
	}

	:global(.token-arc-tooltip__suffix) {
		display: inline-block;
		width: 1ch;
	}

	:global(.token-arc-tooltip__divider),
	:global(.token-arc-tooltip__comma) {
		opacity: 0.72;
	}
</style>
