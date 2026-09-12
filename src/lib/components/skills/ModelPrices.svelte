<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import Spinner from '$lib/components/common/Spinner.svelte';

	type Rates = { input?: number; output?: number };
	type PriceModel = {
		id: string;
		name: string;
		groupLabel: string;
		groupIconUrl: string;
		price: Rates & { mode: 'tokens' | 'request' | 'unavailable'; request?: number };
	};
	const i18n: Writable<I18n> = getContext('i18n');
	let items: PriceModel[] = [];
	let query = '';
	let loading = true;
	let error = false;
	let controller: AbortController | undefined;
	$: filtered = items.filter((model) =>
		`${model.name} ${model.groupLabel}`
			.toLocaleLowerCase()
			.includes(query.trim().toLocaleLowerCase())
	);
	$: groups = [...new Set(filtered.map((model) => model.groupLabel))].map((name) => ({
		name,
		models: filtered.filter((model) => model.groupLabel === name)
	}));
	$: money = new Intl.NumberFormat($i18n.language, {
		style: 'currency',
		currency: 'USD',
		currencyDisplay: 'narrowSymbol',
		minimumFractionDigits: 0,
		maximumFractionDigits: 6
	});
	const amount = (value: number | undefined) => (value === undefined ? '-' : money.format(value));

	async function load() {
		controller?.abort();
		const request = new AbortController();
		controller = request;
		loading = true;
		error = false;
		try {
			const response = await fetch(`${WEBUI_API_BASE_URL}/models/prices`, {
				headers: { Authorization: `Bearer ${localStorage.token}` },
				signal: request.signal
			});
			if (!response.ok) throw new Error('Prices unavailable');
			const data = await response.json();
			items = data.items;
		} catch {
			if (!request.signal.aborted) error = true;
		} finally {
			if (!request.signal.aborted) loading = false;
		}
	}
	onMount(() => {
		void load();
		return () => controller?.abort();
	});
</script>

<div class="prices">
	<div class="price-toolbar">
		<input
			type="search"
			bind:value={query}
			aria-label={$i18n.t('Search Models')}
			placeholder={$i18n.t('Search Models')}
		/>
	</div>
	<div class="price-unit">{$i18n.t('Price per million tokens')}</div>
	{#if error}<p role="alert" class="price-error">
			{$i18n.t('Model prices could not be loaded.')}
		</p>{/if}
	<div class="price-list" aria-busy={loading}>
		{#if loading && !items.length}<div class="price-empty"><Spinner className="size-5" /></div>
		{:else if !groups.length && !error}<p class="price-empty">{$i18n.t('No results found')}</p>{/if}
		{#each groups as group (group.name)}
			<section>
				<h3><img src={group.models[0].groupIconUrl} alt="" />{group.name}</h3>
				<div class="table-scroll">
					<table>
						<thead
							><tr
								><th scope="col">{$i18n.t('Model')}</th><th scope="col">{$i18n.t('Input')}</th><th
									scope="col">{$i18n.t('Output')}</th
								></tr
							></thead
						>
						<tbody>
							{#each group.models as model (model.id)}
								<tr>
									<th scope="row">{model.name}</th>
									<td>{amount(model.price.mode === 'request' ? 0 : model.price.input)}</td>
									<td class:price-note={model.price.mode === 'unavailable'}
										>{model.price.mode === 'request'
											? `${amount(model.price.request)} / ${$i18n.t('request')}`
											: model.price.mode === 'unavailable'
												? $i18n.t('Price unavailable')
												: amount(model.price.output)}</td
									>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
			</section>
		{/each}
	</div>
</div>

<style>
	.prices {
		display: flex;
		flex: 1;
		min-height: 0;
		min-width: 0;
		flex-direction: column;
		padding: 18px 24px 24px;
	}
	.price-toolbar {
		display: flex;
		align-items: center;
		gap: 12px;
	}
	.price-toolbar input {
		flex: 1;
		min-width: 0;
		border: 1px solid rgb(128 128 128 / 16%);
		border-radius: 6px;
		padding: 9px 10px;
		background: transparent;
		font-size: 13px;
	}
	.price-toolbar input:focus-visible {
		outline: 2px solid #478ec3;
		outline-offset: 2px;
	}
	.price-unit {
		padding: 12px 0 8px;
		font-size: 12px;
		color: #737373;
	}
	.price-list {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
	}
	section {
		padding: 16px 0 8px;
	}
	h3 {
		display: flex;
		align-items: center;
		gap: 8px;
		margin: 0 0 8px;
		font-size: 14px;
		font-weight: 500;
	}
	h3 img {
		width: 18px;
		height: 18px;
		object-fit: contain;
	}
	.table-scroll {
		overflow-x: auto;
	}
	table {
		width: 100%;
		min-width: 300px;
		table-layout: fixed;
		border-collapse: collapse;
		font-size: 13px;
	}
	th,
	td {
		height: 44px;
		padding: 10px 6px;
		border-bottom: 1px solid rgb(128 128 128 / 12%);
		text-align: right;
		font-weight: 400;
		overflow-wrap: anywhere;
		font-variant-numeric: tabular-nums;
	}
	th:first-child {
		width: 50%;
		padding-left: 0;
		text-align: start;
	}
	thead th {
		font-size: 12px;
		color: #737373;
	}
	tbody th {
		line-height: 20px;
	}
	.price-note {
		color: #737373;
	}
	.price-empty {
		display: flex;
		min-height: 160px;
		align-items: center;
		justify-content: center;
		font-size: 13px;
		color: #737373;
	}
	.price-error {
		color: #b63838;
		padding: 8px 0;
		font-size: 13px;
	}
	:global(.dark) .price-unit,
	:global(.dark) thead th,
	:global(.dark) .price-note {
		color: #a3a3a3;
	}
	@media (max-width: 640px) {
		.prices {
			padding: 14px 16px 16px;
		}
		.price-toolbar {
			gap: 6px;
		}
	}
</style>
