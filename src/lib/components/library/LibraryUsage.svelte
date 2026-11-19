<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { v4 as uuidv4 } from 'uuid';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Database from '$lib/components/icons/Database.svelte';
	import { formatCredit } from '$lib/utils/subscription';
	import { formatTokenCount } from '$lib/utils/tokenEstimation';
	import details from '../../../../wangh/dsh/packages/client/ui-chat/src/client/chat/stat-dialog.module.css';

	export let result: Record<string, any> = {};
	export let model = '';
	const i18n = getContext<Writable<I18n>>('i18n');
	const id = `library-usage-${uuidv4()}`;
	$: usage = result.usage ?? {};
	$: tokens = Number(usage.total_tokens ?? result.tokens ?? 0);
	$: input = Number(usage.input_tokens ?? 0);
	$: cached = Number(usage.cache_read_tokens ?? 0);
</script>

<Tooltip elementId={id} content={$i18n.t('Usage')} placement="top-end" interactive={true} theme="library-usage"
	tippyOptions={{ appendTo: () => document.body, trigger: 'mouseenter focus click', maxWidth: 'none' }}>
	<button type="button" class="flex h-7 items-center gap-1 rounded-lg px-2 text-xs text-gray-500 transition hover:bg-black/5 hover:text-gray-900 focus-visible:outline focus-visible:outline-2 dark:hover:bg-white/5 dark:hover:text-white" aria-label={$i18n.t('Usage')}>
		<Database className="size-3.5" /> {$i18n.t('Usage')}{#if tokens > 0}<span class="tabular-nums">{formatTokenCount(tokens)}</span>{/if}
	</button>
	<div slot="tooltip" class="hidden">
		<div {id} class="library-usage-card p-4 text-xs">
			<div class={details.title}><span>{$i18n.t('Usage')}</span><span class={details.titleValue}>{formatTokenCount(tokens)}</span></div>
			<div class={details.titleRule}></div>
			<dl class={details.details}>
				{#if model}<dt>{$i18n.t('Model')}</dt><dd class={details.route}>{model}</dd>{/if}
				{#if usage.model_calls != null}<dt>{$i18n.t('Model calls')}</dt><dd>{usage.model_calls}</dd>{/if}
				{#if input > 0}<dt>{$i18n.t('Cache hit')}</dt><dd>{(cached / input * 100).toFixed(1)}%</dd>
					<dt>{$i18n.t('Uncached input')}</dt><dd>{formatTokenCount(Math.max(0, input - cached))}</dd>
					<dt>{$i18n.t('Cache read')}</dt><dd>{formatTokenCount(cached)}</dd>{/if}
				{#if usage.output_tokens != null}<dt>{$i18n.t('Output')}</dt><dd>{formatTokenCount(usage.output_tokens)}</dd>{/if}
				{#if result.pages != null}<dt>{$i18n.t('Pages processed')}</dt><dd>{result.pages}</dd>{/if}
				{#if result.reused_pages > 0}<dt>{$i18n.t('Reused pages')}</dt><dd>{result.reused_pages}</dd>{/if}
				{#if result.entities != null}<dt>{$i18n.t('Graph entities / relations')}</dt><dd>{result.entities} / {result.relations ?? 0}</dd>{/if}
			</dl>
			<div class={details.cost}><span>{$i18n.t('Cost')}</span><span>{formatCredit(result.cost ?? 0, 6)} {$i18n.t('Credit')}</span></div>
		</div>
	</div>
</Tooltip>

<style>
	:global(.tippy-box[data-theme='library-usage']) { border-radius: 12px; background: var(--color-gray-50, #fafafa); color: #525252; box-shadow: 0 8px 32px #0002; }
	:global(.dark .tippy-box[data-theme='library-usage']) { background: #262626; color: #d4d4d4; }
	:global(.tippy-box[data-theme='library-usage'] .tippy-content) { padding: 0; }
	.library-usage-card { width: min(320px, calc(100vw - 24px)); --dsw-alias-label-primary: inherit; --dsw-alias-label-secondary: inherit; --dsw-alias-label-tertiary: inherit; --dsw-alias-border-l2: #8883; }
</style>
