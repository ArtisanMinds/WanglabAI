<script lang="ts">
	import { DropdownMenu } from 'bits-ui';
	import { getContext } from 'svelte';
	import { flyAndScale } from '$lib/utils/transitions';

	import Tooltip from '$lib/components/common/Tooltip.svelte';

	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import Bolt from '$lib/components/icons/Bolt.svelte';
	import ChatBubbleOval from '$lib/components/icons/ChatBubbleOval.svelte';
	import LightBulb from '$lib/components/icons/LightBulb.svelte';
	import GlobeAlt from '$lib/components/icons/GlobeAlt.svelte';

	const i18n = getContext('i18n');

	export type ThinkingMode = 'flash' | 'chat' | 'instant' | 'think' | 'search' | 'low' | 'medium' | 'high' | 'max';

	export let reasoningEffort: ThinkingMode = 'instant';
	export let options: ThinkingMode[] = [];
	export let labels: Partial<Record<ThinkingMode, string>> = {};
	export let descriptions: Partial<Record<ThinkingMode, string>> = {};
	export let modelId: string = '';

	let open = false;

	const ORDER: ThinkingMode[] = ['flash', 'chat', 'instant', 'think', 'search', 'low', 'medium', 'high', 'max'];

	const defaultLabels: Record<ThinkingMode, string> = {
		flash: 'Flash',
		chat: 'Chat',
		instant: 'Instant',
		think: 'Think',
		search: 'Search',
		low: 'Low',
		medium: 'Medium',
		high: 'High',
		max: 'Max'
	};

	const fallbackDescs: Record<ThinkingMode, { en: string; zh: string }> = {
		flash: {
			en: 'Instant response for everyday tasks',
			zh: '即时响应，适用于日常任务'
		},
		chat: {
			en: 'For everyday conversations and writing',
			zh: '日常对话与文章写作'
		},
		instant: {
			en: 'Instant response for everyday tasks',
			zh: '即时响应，适用于日常任务'
		},
		think: {
			en: 'Deep reasoning for complex problems',
			zh: '深度推理，适用于复杂问题'
		},
		search: {
			en: 'Multi-agent parallel search',
			zh: '多智能体并行搜索'
		},
		low: {
			en: 'Fast response with light reasoning',
			zh: '快速响应，轻量推理'
		},
		medium: {
			en: 'Balances speed and reasoning depth',
			zh: '平衡速度与推理深度'
		},
		high: {
			en: 'Deeper reasoning for complex problems',
			zh: '更深推理深度，适用于复杂问题'
		},
		max: {
			en: 'Maximum reasoning depth for hardest problems',
			zh: '最大推理深度，适用于最复杂问题'
		}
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

	const sortOptions = (opts: ThinkingMode[]) => {
		const unique = Array.from(new Set(opts.map(normalize)));
		return unique.sort((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b));
	};

	$: normalizedOptions = sortOptions(options);
	$: nonBaseLevels = normalizedOptions.filter((o) => o !== 'instant' && o !== 'flash' && o !== 'chat' && o !== 'think' && o !== 'search');
	$: totalLevels = nonBaseLevels.length;

	$: reasoningEffort = normalize(reasoningEffort);
	$: if (normalizedOptions.length > 0 && !normalizedOptions.includes(reasoningEffort)) {
		const desiredIdx = ORDER.indexOf(reasoningEffort);
		const candidates = normalizedOptions
			.map((o) => ({ o, idx: ORDER.indexOf(o) }))
			.filter((x) => x.idx <= desiredIdx);

		reasoningEffort = (candidates.sort((a, b) => b.idx - a.idx)[0]?.o ?? normalizedOptions[0]) as ThinkingMode;
	}

	// Read per-model preference when model changes
	$: if (modelId && normalizedOptions.length > 0) {
		try {
			const saved = localStorage.getItem(`thinking-effort:${modelId}`);
			if (saved) {
				const n = normalize(saved);
				if (normalizedOptions.includes(n)) {
					reasoningEffort = n;
				} else {
					reasoningEffort = normalizedOptions[0];
				}
			} else {
				reasoningEffort = normalizedOptions[0];
			}
		} catch {
			reasoningEffort = normalizedOptions[0];
		}
	}

	$: isZh = String($i18n?.language || '').toLowerCase().startsWith('zh');
	$: tooltipText = isZh ? '思考级别' : 'Thinking Level';

	const getLabel = (value: ThinkingMode) => labels[value] || defaultLabels[value] || value;

	const getDescription = (value: ThinkingMode) => {
		const fromProps = descriptions[value];
		if (typeof fromProps === 'string' && fromProps.trim().length > 0) {
			return fromProps;
		}
		const d = fallbackDescs[value];
		return isZh ? d.zh : d.en;
	};

	const getLevelIndex = (value: ThinkingMode) => {
		if (value === 'instant' || value === 'flash' || value === 'chat' || value === 'think' || value === 'search') return 0;
		const idx = nonBaseLevels.indexOf(value);
		return idx >= 0 ? idx + 1 : 0;
	};

	const savePreference = (mode: ThinkingMode) => {
		try {
			if (modelId) localStorage.setItem(`thinking-effort:${modelId}`, mode);
		} catch {}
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
					<ChatBubbleOval className="size-4 shrink-0 text-gray-500 dark:text-gray-400" strokeWidth="1.8" />
				{:else if reasoningEffort === 'instant' || reasoningEffort === 'flash'}
					<Bolt className="size-4 shrink-0 text-gray-500 dark:text-gray-400" strokeWidth="1.8" />
				{:else if reasoningEffort === 'think'}
					<LightBulb className="size-4 shrink-0 text-gray-500 dark:text-gray-400" strokeWidth="1.8" />
				{:else if reasoningEffort === 'search'}
					<GlobeAlt className="size-4 shrink-0 text-gray-500 dark:text-gray-400" strokeWidth="1.8" />
				{:else}
					{@const level = getLevelIndex(reasoningEffort)}
					<svg
						class="size-4 shrink-0 text-gray-500 dark:text-gray-400"
						viewBox={`0 0 ${totalLevels * 3 - 1} 12`}
						aria-hidden="true"
					>
						{#each Array(totalLevels) as _, i (i)}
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

				<span class="w-14 text-center whitespace-nowrap">{getLabel(reasoningEffort)}</span>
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
								{#each Array(totalLevels) as _, i (i)}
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
