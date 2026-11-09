<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { ArrowRight, Search as SearchIcon, Type } from 'lucide-svelte';
	import Photo from '$lib/components/icons/Photo.svelte';

	type Rates = { input?: number; output?: number };
	type PriceModel = {
		id: string;
		name: string;
		groupLabel: string;
		groupIconUrl: string;
		inputModalities: string[];
		outputModalities: string[];
		price: Rates & { mode: 'tokens' | 'request' | 'unavailable'; request?: number };
	};
	const i18n: Writable<I18n> = getContext('i18n');
	let items: PriceModel[] = [];
	let tools: { id: string; name: string; price: { mode: 'request' | 'unavailable'; request?: number } }[] = [];
	let loading = true;
	let error = false;
	let controller: AbortController | undefined;
	$: groups = [...new Set(items.map((model) => model.groupLabel))].map((name) => ({
		name,
		models: items.filter((model) => model.groupLabel === name)
	}));
	$: numberFormat = new Intl.NumberFormat($i18n.language, {
		style: 'decimal',
		minimumFractionDigits: 0,
		maximumFractionDigits: 6
	});
	const amount = (value: number | undefined) =>
		value === undefined ? '-' : numberFormat.format(value);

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
			tools = data.tools ?? [];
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
	{#if error}<p role="alert" class="price-error">
			{$i18n.t('Model information could not be loaded.')}
		</p>{/if}
	<div class="price-list" aria-busy={loading}>
		{#if loading && !items.length}<div class="price-empty"><Spinner className="size-5" /></div>
		{:else if !groups.length && !tools.length && !error}<p class="price-empty">{$i18n.t('No results found')}</p>{/if}
		{#each groups as group (group.name)}
			<section>
				<h3><img src={group.models[0].groupIconUrl} alt="" />{group.name}</h3>
				<div class="table-scroll">
					<table>
						<colgroup>
							<col class="model-column" />
							<col class="modality-column" />
							<col class="price-column" />
						</colgroup>
						<thead>
							<tr>
								<th scope="col" class="model-heading">{$i18n.t('Model')}</th>
								<th scope="col">{$i18n.t('Modalities')}</th>
								<th scope="col" class="numeric">{$i18n.t('Price')}</th>
							</tr>
						</thead>
						<tbody>
							{#each group.models as model (model.id)}
								<tr>
									<th scope="row">{model.name}</th>
									<td>
										<div class="modality-list">
											{#each [model.inputModalities, model.outputModalities] as modalities, direction}
												{#if direction === 1}<ArrowRight
														size={12}
														strokeWidth={1.5}
														aria-hidden="true"
													/>{/if}
												<div class="modality-group">
													{#each ['text', 'image'] as modality}
														{@const enabled = modalities.includes(modality)}
														{@const label = `${$i18n.t(direction === 0 ? 'Input' : 'Output')}: ${$i18n.t(modality === 'text' ? 'Text' : 'Image modality')}${enabled ? '' : ` (${$i18n.t('Not supported')})`}`}
														<span
															class="modality-icon"
															class:enabled
															role="img"
															aria-label={label}
															title={label}
														>
															{#if modality === 'text'}<Type
																	size={16}
																	strokeWidth={1.5}
																	aria-hidden="true"
																/>
															{:else}<Photo className="size-4" />{/if}
														</span>
													{/each}
												</div>
											{/each}
										</div>
									</td>
									<td
										class="numeric"
										class:price-note={model.price.mode === 'unavailable'}
									>
										{#if model.price.mode === 'unavailable'}{$i18n.t('Price unavailable')}
										{:else}
											<div class="model-rate">
												<span class="rate"
													>{#if !model.outputModalities.includes('image') || (model.price.mode === 'tokens' && model.price.input !== 0)}<span class="direction-rate"
														>{$i18n.t('Input')}
														{amount(model.price.mode === 'request' ? 0 : model.price.input)}</span
													>
													/{/if}
													<span class="direction-rate"
														>{$i18n.t('Output')}
														{amount(
															model.price.mode === 'request'
																? model.price.request
																: model.price.output
														)}</span
													></span
												>
												<span class="price-unit"
													>{$i18n.t(
														model.price.mode === 'request' ? 'per request' : 'per million tokens'
													)}</span
												>
											</div>
										{/if}
									</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
			</section>
		{/each}
		{#if tools.length}
			<section>
				<h3><SearchIcon size={18} strokeWidth={1.5} aria-hidden="true" />{$i18n.t('Search services')}</h3>
				<div class="table-scroll"><table>
					<colgroup>
						<col class="model-column" />
						<col class="modality-column" />
						<col class="price-column" />
					</colgroup>
					<thead><tr><th scope="col" class="model-heading">{$i18n.t('Tool')}</th><th scope="col" aria-hidden="true"></th><th scope="col" class="numeric">{$i18n.t('Price')}</th></tr></thead>
					<tbody>{#each tools as tool (tool.id)}
						<tr><th scope="row">{tool.id === 'deepseek-search' ? 'web_search' : tool.id === 'deepseek-fetch' ? 'web_fetch' : tool.name}</th>
							<td></td>
							<td class="numeric">{#if tool.price.mode === 'request'}{amount(tool.price.request)} <span class="price-unit">{$i18n.t('per request')}</span>{:else}<span class="price-note">{$i18n.t('Price unavailable')}</span>{/if}</td></tr>
					{/each}</tbody>
				</table></div>
			</section>
		{/if}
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
	.price-unit {
		display: inline-block;
		font-size: 11px;
		white-space: nowrap;
		color: #737373;
	}
	.model-rate {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		justify-content: flex-end;
		gap: 2px 8px;
		font-size: 12px;
		font-weight: 400;
	}
	.price-list {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
	}
	.modality-list {
		display: grid;
		grid-template-columns: minmax(0, 1fr) 12px minmax(0, 1fr);
		align-items: center;
		justify-items: center;
		gap: 6px;
		width: 108px;
		margin-inline: auto;
		height: 20px;
		color: #a3a3a3;
	}
	.modality-group {
		display: flex;
		align-items: center;
		justify-content: center;
		gap: 4px;
	}
	.direction-rate {
		display: inline-block;
		white-space: nowrap;
	}
	.modality-icon {
		display: grid;
		place-items: center;
		flex: none;
		width: 16px;
		height: 16px;
		color: #d4d4d4;
	}
	.modality-icon.enabled {
		color: #262626;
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
		min-width: 340px;
		table-layout: fixed;
		border-collapse: collapse;
		font-size: 13px;
	}
	th,
	td {
		height: 44px;
		padding: 10px 6px;
		border-bottom: 1px solid rgb(128 128 128 / 12%);
		text-align: center;
		vertical-align: middle;
		font-weight: 400;
		overflow-wrap: anywhere;
		font-variant-numeric: tabular-nums;
	}
	.model-column,
	.price-column {
		width: calc(50% - 60px);
	}
	.modality-column {
		width: 120px;
	}
	.model-heading,
	th[scope='row'] {
		padding-left: 0;
		text-align: start;
	}
	.numeric {
		text-align: right;
	}
	thead th {
		height: 28px;
		padding-block: 5px;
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
	:global(.dark) .modality-icon {
		color: #525252;
	}
	:global(.dark) .modality-icon.enabled {
		color: #e5e5e5;
	}
	@media (max-width: 640px) {
		.prices {
			padding: 14px 16px 16px;
		}
	}
</style>
