<script context="module" lang="ts">
	/** True when the balance is known and below the estimate's upper bound. */
	export function overBudget(high: number | null | undefined, balance: number | null | undefined) {
		return typeof high === 'number' && typeof balance === 'number' && Number.isFinite(balance) && balance < high;
	}
</script>

<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import { formatCredit, formatCreditEstimate } from '$lib/utils/subscription';

	export let show = false;
	/** Estimated cost range; unknown when the run already failed for lack of credit. */
	export let low: number | null = null;
	export let high: number | null = null;
	export let balance: number | null = null;
	export let onContinue: (() => void) | null = null;
	const i18n = getContext<Writable<I18n>>('i18n');
	$: message = typeof high === 'number'
		? $i18n.t('Estimated {{estimate}} credits; your balance is {{balance}}. AI guide is not recommended.', { estimate: formatCreditEstimate(low ?? high, high), balance: formatCredit(balance) })
		: $i18n.t('Your balance is not enough for AI guide. Finished pages are saved; add credit, then retry.');
</script>

<ConfirmDialog bind:show title={$i18n.t('Insufficient balance')} {message}
	confirmLabel={$i18n.t(onContinue ? 'Continue anyway' : 'OK')} cancelLabel={$i18n.t('Cancel')}
	onConfirm={() => onContinue?.()} />
