<script lang="ts">
	import { DropdownMenu } from 'bits-ui';
	import { getContext } from 'svelte';
	import { flyAndScale } from '$lib/utils/transitions';
	import { user } from '$lib/stores';

	import Tooltip from '$lib/components/common/Tooltip.svelte';

	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import Bolt from '$lib/components/icons/Bolt.svelte';
	import ChatBubbleOval from '$lib/components/icons/ChatBubbleOval.svelte';
	import LightBulb from '$lib/components/icons/LightBulb.svelte';
	import GlobeAlt from '$lib/components/icons/GlobeAlt.svelte';

	const i18n = getContext('i18n');

	export type ThinkingMode =
		| 'flash'
		| 'chat'
		| 'instant'
		| 'think'
		| 'search'
		| 'low'
		| 'medium'
		| 'high'
		| 'xhigh'
		| 'max';

	export let reasoningEffort: ThinkingMode = 'instant';
	export let options: ThinkingMode[] = [];
	export let labels: Partial<Record<ThinkingMode, string>> = {};
	export let descriptions: Partial<Record<ThinkingMode, string>> = {};
	export let modelId: string = '';
	export let defaultOption: ThinkingMode = 'instant';

	let open = false;

	const getPreferenceKey = () => {
		const userId = $user?.id ?? 'anonymous';
		return `thinking-effort:user:${userId}`;
	};

	const ORDER: ThinkingMode[] = [
		'flash',
		'chat',
		'instant',
		'think',
		'search',
		'low',
		'medium',
		'high',
		'xhigh',
		'max'
	];
	const ORDER_INDEX: Record<ThinkingMode, number> = {
		flash: 0,
		chat: 1,
		instant: 2,
		think: 3,
		search: 4,
		low: 5,
		medium: 6,
		high: 7,
		xhigh: 8,
		max: 8
	};

	const defaultLabelKeys: Record<ThinkingMode, string> = {
		flash: 'Flash',
		chat: 'Chat',
		instant: 'Instant',
		think: 'Think',
		search: 'Search',
		low: 'Low',
		medium: 'Medium',
		high: 'High',
		xhigh: 'Max',
		max: 'Max'
	};

	const defaultDescriptionKeys: Record<ThinkingMode, string> = {
		flash: 'Instant response for everyday tasks',
		chat: 'For everyday conversations and writing',
		instant: 'Instant response for everyday tasks',
		think: 'Deep reasoning for complex problems',
		search: 'Multi-agent parallel search',
		low: 'Fast response with light reasoning',
		medium: 'Balances speed and reasoning depth',
		high: 'Deeper reasoning for complex problems',
		xhigh: 'Maximum reasoning depth for hardest problems',
		max: 'Maximum reasoning depth for hardest problems'
	};

	const normalize = (value: unknown): ThinkingMode => {
		const v = String(value ?? '')
			.trim()
			.toLowerCase();

		if (v === 'none') return 'instant';
		if (v === 'xhigh') return 'max';
		if ((ORDER as string[]).includes(v)) return v as ThinkingMode;
		return 'instant';
	};

	const resolveAliasForOptions = (value: ThinkingMode, allowed: ThinkingMode[]) => {
		if (allowed.includes(value)) return value;
		if (value === 'max' && allowed.includes('xhigh')) return 'xhigh';
		if (value === 'xhigh' && allowed.includes('max')) return 'max';
		return value;
	};

	const sortOptions = (opts: ThinkingMode[]) => {
		const unique = Array.from(new Set(opts.map(normalize)));
		return unique.sort((a, b) => ORDER_INDEX[a] - ORDER_INDEX[b]);
	};

	$: normalizedOptions = sortOptions(options);
	$: nonBaseLevels = normalizedOptions.filter(
		(o) =>
			o !== 'instant' &&
			o !== 'flash' &&
			o !== 'chat' &&
			o !== 'think' &&
			o !== 'search'
	);
	$: totalLevels = nonBaseLevels.length;

	$: reasoningEffort = resolveAliasForOptions(normalize(reasoningEffort), normalizedOptions);
	$: if (normalizedOptions.length > 0 && !normalizedOptions.includes(reasoningEffort)) {
		const desiredIdx = ORDER_INDEX[reasoningEffort];
		const candidates = normalizedOptions
			.map((o) => ({ o, idx: ORDER_INDEX[o] }))
			.filter((x) => x.idx <= desiredIdx);

		reasoningEffort = (candidates.sort((a, b) => b.idx - a.idx)[0]?.o ??
			normalizedOptions[0]) as ThinkingMode;
	}

	// Read per-user preference when options/model change
	$: if (modelId && normalizedOptions.length > 0) {
		try {
			const saved =
				localStorage.getItem(getPreferenceKey()) ??
				localStorage.getItem(`thinking-effort:${modelId}`);
			if (saved) {
				const n = resolveAliasForOptions(normalize(saved), normalizedOptions);
				if (normalizedOptions.includes(n)) {
					reasoningEffort = n;
				} else {
					const preferred = resolveAliasForOptions(normalize(defaultOption), normalizedOptions);
					reasoningEffort = normalizedOptions.includes(preferred)
						? preferred
						: normalizedOptions[0];
				}
			} else {
				const preferred = resolveAliasForOptions(normalize(defaultOption), normalizedOptions);
				reasoningEffort = normalizedOptions.includes(preferred) ? preferred : normalizedOptions[0];
			}
		} catch {
			const preferred = resolveAliasForOptions(normalize(defaultOption), normalizedOptions);
			reasoningEffort = normalizedOptions.includes(preferred) ? preferred : normalizedOptions[0];
		}
	}

	$: tooltipText = $i18n.t('Thinking Level');

	const getLabel = (value: ThinkingMode) => labels[value] || defaultLabelKeys[value] || value;

	const getDescription = (value: ThinkingMode) => {
		const fromProps = descriptions[value];
		if (typeof fromProps === 'string' && fromProps.trim().length > 0) {
			return fromProps;
		}
		return $i18n.t(defaultDescriptionKeys[value]);
	};

	const getLevelIndex = (value: ThinkingMode) => {
		if (
			value === 'instant' ||
			value === 'flash' ||
			value === 'chat' ||
			value === 'think' ||
			value === 'search'
		)
			return 0;
		const idx = nonBaseLevels.indexOf(value);
		return idx >= 0 ? idx + 1 : 0;
	};

	const savePreference = (mode: ThinkingMode) => {
		try {
			localStorage.setItem(getPreferenceKey(), mode);
		} catch (error) {
			void error;
		}
	};

	const barHeight = (barIdx: number, total: number) => {
		const minH = 4;
		const maxH = 12;
		if (total <= 1) return maxH;
		return Math.round(minH + ((maxH - minH) * barIdx) / (total - 1));
	};
</script>

{#if normalizedOptions.length > 0}
	<DropdownMenu.Root bind:open typeahead={false} closeFocus={false}>
		<Tooltip content={tooltipText} className="inline-flex">
			<DropdownMenu.Trigger
				class="inline-flex h-8 items-center justify-center gap-1.5 px-2.5 rounded-full text-sm font-medium transition-all duration-200 focus:outline-hidden cursor-pointer
					text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800"
				aria-label={tooltipText}
			>
				{#if reasoningEffort === 'chat'}
					<ChatBubbleOval
						className="size-4 shrink-0 text-gray-500 dark:text-gray-400"
						strokeWidth="1.8"
					/>
				{:else if reasoningEffort === 'instant' || reasoningEffort === 'flash'}
					<Bolt className="size-4 shrink-0 text-gray-500 dark:text-gray-400" strokeWidth="1.8" />
				{:else if reasoningEffort === 'think'}
					<LightBulb
						className="size-4 shrink-0 text-gray-500 dark:text-gray-400"
						strokeWidth="1.8"
					/>
				{:else if reasoningEffort === 'search'}
					<GlobeAlt
						className="size-4 shrink-0 text-gray-500 dark:text-gray-400"
						strokeWidth="1.8"
					/>
				{:else}
					{@const level = getLevelIndex(reasoningEffort)}
					<svg
						class="size-4 shrink-0 text-gray-500 dark:text-gray-400"
						viewBox={`0 0 ${totalLevels * 3 - 1} 12`}
						aria-hidden="true"
					>
						{#each Array.from({ length: totalLevels }, (_, idx) => idx) as i (i)}
							{@const h = barHeight(i, totalLevels)}
							<rect
								x={i * 3}
								y={12 - h}
								width="2"
								height={h}
								rx="0.75"
								fill="currentColor"
								opacity={i < level ? 1 : 0.25}
							/>
						{/each}
					</svg>
				{/if}

				<span class="w-16 text-center whitespace-nowrap">{getLabel(reasoningEffort)}</span>
				<ChevronDown className="size-3.5 text-gray-400 dark:text-gray-500" strokeWidth="2.3" />
			</DropdownMenu.Trigger>
		</Tooltip>

		<DropdownMenu.Content
			class="w-full min-w-[280px] max-w-70 rounded-2xl px-1 py-1 border border-gray-100 dark:border-gray-800 z-50 bg-white dark:bg-gray-850 dark:text-white shadow-lg max-h-72 overflow-y-auto overflow-x-hidden scrollbar-thin transition"
			sideOffset={4}
			alignOffset={-6}
			side="bottom"
			align="start"
			transition={flyAndScale}
		>
			{#each normalizedOptions as opt (opt)}
				<DropdownMenu.Item
					class="flex items-center gap-2.5 px-3 py-1.5 text-sm cursor-pointer rounded-xl transition-colors
						hover:bg-gray-50 dark:hover:bg-gray-800/50"
					on:click={() => {
						reasoningEffort = opt;
						savePreference(opt);
						open = false;
					}}
				>
					<div class="shrink-0 text-gray-500 dark:text-gray-300">
						{#if opt === 'chat'}
							<ChatBubbleOval className="size-4.5" strokeWidth="1.8" />
						{:else if opt === 'instant' || opt === 'flash'}
							<Bolt className="size-4.5" strokeWidth="1.8" />
						{:else if opt === 'think'}
							<LightBulb className="size-4.5" strokeWidth="1.8" />
						{:else if opt === 'search'}
							<GlobeAlt className="size-4.5" strokeWidth="1.8" />
						{:else}
							{@const level = getLevelIndex(opt)}
							<svg class="size-4.5" viewBox={`0 0 ${totalLevels * 3 - 1} 12`} aria-hidden="true">
								{#each Array.from({ length: totalLevels }, (_, idx) => idx) as i (i)}
									{@const h = barHeight(i, totalLevels)}
									<rect
										x={i * 3}
										y={12 - h}
										width="2"
										height={h}
										rx="0.75"
										fill="currentColor"
										opacity={i < level ? 1 : 0.25}
									/>
								{/each}
							</svg>
						{/if}
					</div>

					<div class="flex-1 min-w-0">
						<div class="text-sm font-medium text-gray-800 dark:text-gray-100">
							{getLabel(opt)}
						</div>
						<div class="text-[11px] leading-tight text-gray-500 dark:text-gray-400 mt-0.5">
							{getDescription(opt)}
						</div>
					</div>

					{#if reasoningEffort === opt}
						<Check className="size-3.5 text-gray-900 dark:text-gray-100 shrink-0" />
					{/if}
				</DropdownMenu.Item>
			{/each}
		</DropdownMenu.Content>
	</DropdownMenu.Root>
{/if}
