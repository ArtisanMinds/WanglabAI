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
	export let low: number | null = null;
	export let high: number | null = null;
	export let balance: number | null = null;
	export let onContinue: (() => void) | null = null;
	const i18n = getContext<Writable<I18n>>('i18n');
	$: message = $i18n.t(balance === null
		? 'Estimated {{estimate}} credits. Start the AI guide anyway?'
		: 'Estimated {{estimate}} credits; your balance is {{balance}}. Start the AI guide anyway?',
		{ estimate: formatCreditEstimate(low ?? high ?? 0, high ?? undefined), balance: formatCredit(balance) });
</script>

<ConfirmDialog bind:show title={$i18n.t('Estimated cost exceeds balance')} {message}
	confirmLabel={$i18n.t(onContinue ? 'Continue anyway' : 'OK')} cancelLabel={$i18n.t('Cancel')}
	onConfirm={() => onContinue?.()} />
