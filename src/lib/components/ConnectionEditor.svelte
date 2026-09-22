<script lang="ts">
	import { getContext, tick } from 'svelte';
	import { v4 as uuidv4 } from 'uuid';
	import { toast } from 'svelte-sonner';
	import { verifyOpenAIConnection } from '$lib/apis/openai';
	import {
		connectionApiLabel,
		connectionApiType,
		connectionModelDrafts,
		withConnectionModels
	} from '$lib/utils/model-connections';
	import type { ModelConnection } from '$lib/utils/model-connections';
	import SensitiveInput from '$lib/components/common/SensitiveInput.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Switch from '$lib/components/common/Switch.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tags from '$lib/components/common/Tags.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import ArrowPath from '$lib/components/icons/ArrowPath.svelte';

	const i18n = getContext('i18n');
	const editorId = `connection-${uuidv4()}`;

	export let connection: ModelConnection | null = null;
	export let direct = false;
	export let onSubmit: (connection: ModelConnection) => Promise<void> | void;
	export let onCancel: () => void;

	let url = connection?.url ?? '';
	let name = connection?.config.name ?? '';
	let key = connection?.key ?? '';
	let apiType = connectionApiType(connection?.config.api_type);
	let authType = connection?.config.auth_type ?? 'bearer';
	let enabled = connection?.config.enable ?? true;
	let headers = connection?.config.headers
		? JSON.stringify(connection.config.headers, null, 2)
		: '';
	let tags = connection?.config.tags ?? [];
	let modelRows = connectionModelDrafts(connection?.config ?? {});
	let loading = false;
	let verifying = false;
	let error = '';
	let form: HTMLFormElement;

	const inputClass =
		'w-full min-w-0 rounded-lg border border-gray-200 bg-transparent px-2.5 py-2 text-sm text-gray-900 outline-hidden focus:border-gray-400 dark:border-gray-700 dark:text-gray-100 dark:focus:border-gray-500';
	const iconClass =
		'flex size-8 shrink-0 items-center justify-center rounded-lg text-gray-500 hover:bg-gray-100 disabled:opacity-40 dark:hover:bg-gray-800';
	const fieldClass = 'flex min-w-0 flex-col gap-1.5 text-xs text-gray-500 dark:text-gray-400';
	const modelProviders = {
		openai: 'OpenAI',
		anthropic: 'Anthropic',
		deepseek: 'DeepSeek',
		google: 'Google',
		xai: 'xAI',
		moonshotai: 'Moonshot AI',
		zai: 'Z.AI',
		mistral: 'Mistral',
		minimax: 'MiniMax'
	};

	const parseHeaders = (): Record<string, string> | undefined => {
		if (!headers.trim()) return undefined;
		const value: unknown = JSON.parse(headers);
		if (
			value === null ||
			typeof value !== 'object' ||
			Array.isArray(value) ||
			Object.values(value).some((item) => typeof item !== 'string')
		) {
			throw new Error($i18n.t('Headers must be a valid JSON object'));
		}
		return value as Record<string, string>;
	};

	const verify = async () => {
		if (verifying || !url.trim()) return;
		verifying = true;
		error = '';
		try {
			await verifyOpenAIConnection(
				localStorage.token,
				{
					url: url.trim().replace(/\/+$/, ''),
					key,
					config: { auth_type: authType, api_type: apiType, headers: parseHeaders() }
				},
				direct
			);
			toast.success($i18n.t('Server connection verified'));
		} catch (reason) {
			error = reason instanceof Error ? reason.message : String(reason);
		} finally {
			verifying = false;
		}
	};

	const submit = async () => {
		if (loading || !form.reportValidity()) return;
		error = '';
		const ids = modelRows.map((model) => model.id.trim());
		if (ids.some((id) => !id)) {
			error = $i18n.t('Model ID is required');
			return;
		}
		if (new Set(ids).size !== ids.length) {
			error = $i18n.t('Model IDs must be unique');
			return;
		}
		loading = true;
		try {
			const config = withConnectionModels(connection?.config ?? {}, modelRows);
			await onSubmit({
				url: url.trim().replace(/\/+$/, ''),
				key,
				config: {
					...config,
					name: name.trim(),
					enable: enabled,
					api_type: apiType,
					auth_type: authType,
					headers: parseHeaders(),
					tags,
					connection_type: config.connection_type ?? 'external'
				}
			});
		} catch (reason) {
			error = reason instanceof Error ? reason.message : String(reason);
		} finally {
			loading = false;
		}
	};

	const addModel = async () => {
		modelRows = [...modelRows, { id: '', name: '', catalogProvider: '' }];
		await tick();
		form.querySelector<HTMLInputElement>(`[data-model-id="${modelRows.length - 1}"]`)?.focus();
	};

	const removeModel = (index: number) => {
		modelRows = modelRows.filter((_, at) => at !== index);
	};
</script>

<form
	class="connection-editor min-w-0"
	class:direct
	bind:this={form}
	on:submit|preventDefault|stopPropagation={submit}
>
	<fieldset disabled={loading} class="min-w-0 space-y-4">
		<div class="flex items-end gap-3">
			<label class={`${fieldClass} flex-1`}>
				<span>{$i18n.t('Connection Name')}</span>
				<input
					class={inputClass}
					bind:value={name}
					placeholder={$i18n.t(connectionApiLabel(apiType))}
					autocomplete="off"
				/>
			</label>
			<div class="pb-2.5">
				<Tooltip content={enabled ? $i18n.t('Enabled') : $i18n.t('Disabled')}>
					<span id={`${editorId}-enabled`} class="sr-only">{$i18n.t('Enabled')}</span>
					<Switch bind:state={enabled} ariaLabelledbyId={`${editorId}-enabled`} />
				</Tooltip>
			</div>
		</div>

		<div class={fieldClass}>
			<span id={`${editorId}-key`}>{$i18n.t('API Key')}</span>
			<div
				class="rounded-lg border border-gray-200 px-2.5 py-2 dark:border-gray-700"
				aria-labelledby={`${editorId}-key`}
			>
				<SensitiveInput bind:value={key} placeholder={$i18n.t('API Key')} required={false} />
			</div>
		</div>

		<details open class="group/custom min-w-0 border-t border-gray-100 pt-3 dark:border-gray-800">
			<summary
				class="flex cursor-pointer list-none items-center gap-1.5 text-xs font-medium text-gray-600 dark:text-gray-400"
			>
				<span class="group-open/custom:rotate-90"><ChevronRight className="size-3.5" /></span>
				{$i18n.t('Customized settings')}
			</summary>
			<div class="min-w-0 space-y-4 pt-3">
				<div class="flex items-end gap-1.5">
					<label class={`${fieldClass} flex-1`}>
						<span>{$i18n.t('API Base URL')}</span>
						<input
							class={inputClass}
							bind:value={url}
							type="url"
							placeholder="https://api.example.com/v1"
							autocomplete="off"
							required
						/>
					</label>
					<Tooltip content={$i18n.t('Verify Connection')}>
						<button
							type="button"
							class={`${iconClass} mb-1`}
							aria-label={$i18n.t('Verify Connection')}
							disabled={verifying || !url.trim()}
							on:click={verify}
						>
							{#if verifying}<Spinner className="size-4" />{:else}<ArrowPath
									className="size-4"
								/>{/if}
						</button>
					</Tooltip>
				</div>

				{#if !direct}
					<label class={fieldClass}>
						<span>{$i18n.t('API format')}</span>
						<select class={`${inputClass} dark:bg-gray-900`} bind:value={apiType}>
							{#each ['openai', 'responses', 'anthropic', 'gemini'] as api}
								<option value={api}>{$i18n.t(connectionApiLabel(api))}</option>
							{/each}
							{#if !['openai', 'responses', 'anthropic', 'gemini'].includes(apiType)}
								<option value={apiType}>{$i18n.t(connectionApiLabel(apiType))}</option>
							{/if}
						</select>
					</label>
				{/if}

				<section
					class="min-w-0 border-t border-gray-100 pt-3 dark:border-gray-800"
					aria-label={$i18n.t('Models')}
				>
					<div class="mb-2 text-xs font-medium text-gray-600 dark:text-gray-400">
						{$i18n.t('Models')}
					</div>
					<div class="space-y-2">
						<div class="model-row model-columns text-xs text-gray-500 dark:text-gray-400" aria-hidden="true">
							<span>{$i18n.t('Upstream model ID')}</span>
							<span>{$i18n.t('Display name (optional)')}</span>
							{#if !direct}<span>{$i18n.t('Model provider')}</span>{/if}
						</div>
						{#each modelRows as model, index}
							<div
								class="min-w-0 border-b border-gray-100 pb-2 dark:border-gray-800"
								data-connection-model
							>
								<div class="model-row">
									<label class="model-id min-w-0">
										<span class="model-mobile-label">{$i18n.t('Upstream model ID')}</span>
										<input
										class={inputClass}
										bind:value={model.id}
										data-model-id={index}
										aria-label={`${$i18n.t('Upstream model ID')} ${index + 1}`}
										placeholder={$i18n.t('Upstream model ID')}
										required
									/>
									</label>
									<label class="model-name min-w-0">
										<span class="model-mobile-label">{$i18n.t('Display name (optional)')}</span>
										<input
										class={inputClass}
										bind:value={model.name}
										aria-label={`${$i18n.t('Display name (optional)')} ${index + 1}`}
										placeholder={model.id || $i18n.t('Display name (optional)')}
									/>
									</label>
									{#if !direct}
										<label class="model-provider min-w-0">
											<span class="model-mobile-label">{$i18n.t('Model provider')}</span>
											<select
												class={`${inputClass} dark:bg-gray-900`}
												bind:value={model.catalogProvider}
												aria-label={`${$i18n.t('Model provider')} ${index + 1}`}
											>
												<option value="">{$i18n.t('Custom')}</option>
												{#each Object.entries(modelProviders) as [provider, label]}
													<option value={provider}>{label}</option>
												{/each}
												{#if model.catalogProvider && !(model.catalogProvider in modelProviders)}
													<option value={model.catalogProvider}>{model.catalogProvider}</option>
												{/if}
											</select>
										</label>
									{/if}
									<Tooltip content={$i18n.t('Remove model')}>
										<button
											type="button"
											class={iconClass}
											aria-label={`${$i18n.t('Remove model')} ${index + 1}`}
											on:click={() => removeModel(index)}
										>
											<GarbageBin className="size-4" />
										</button>
									</Tooltip>
								</div>
							</div>
						{/each}
					</div>
					{#if apiType !== 'mix_think'}
						<button
							type="button"
							class="mt-2 flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-sm hover:bg-gray-100 dark:hover:bg-gray-800"
							on:click={addModel}
						>
							<Plus className="size-4" />{$i18n.t('Add model')}
						</button>
					{/if}
				</section>

				<details class="group/advanced border-t border-gray-100 pt-3 dark:border-gray-800">
					<summary class="flex cursor-pointer list-none items-center gap-1.5 text-xs text-gray-500">
						<span class="group-open/advanced:rotate-90"><ChevronRight className="size-3.5" /></span
						>{$i18n.t('Advanced')}
					</summary>
					<div class="space-y-3 pt-3">
						<label class={fieldClass}>
							<span>{$i18n.t('Auth')}</span>
							<select class={`${inputClass} dark:bg-gray-900`} bind:value={authType}>
								<option value="bearer">{$i18n.t('Bearer')}</option>
								<option value="none">{$i18n.t('None')}</option>
								<option value="session">{$i18n.t('Session')}</option>
								{#if !direct}<option value="system_oauth">{$i18n.t('OAuth')}</option>{/if}
							</select>
						</label>
						{#if !direct}
							<label class={fieldClass}>
								<span>{$i18n.t('Headers')}</span>
								<textarea class={inputClass} bind:value={headers} rows="3" placeholder={'{}'}
								></textarea>
							</label>
						{/if}
						<div class={fieldClass}>
							<span>{$i18n.t('Tags')}</span>
							<Tags
								bind:tags
								on:add={(event) => {
									tags = [...tags, { name: event.detail }];
								}}
								on:delete={(event) => {
									tags = tags.filter((tag) => tag.name !== event.detail);
								}}
							/>
						</div>
					</div>
				</details>
			</div>
		</details>
		{#if error}<div class="break-words text-sm text-red-600 dark:text-red-400" role="alert">
				{error}
			</div>{/if}
		<div class="flex justify-end gap-2 pt-1">
			<button
				type="button"
				class="rounded-lg px-3 py-2 text-sm hover:bg-gray-100 dark:hover:bg-gray-800"
				on:click={onCancel}>{$i18n.t('Cancel')}</button
			>
			<button
				type="submit"
				class="flex items-center gap-2 rounded-lg bg-black px-3 py-2 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-black"
			>
				{#if loading}<Spinner className="size-4" />{/if}{$i18n.t('Apply')}
			</button>
		</div>
	</fieldset>
</form>

<style>
	.connection-editor {
		container: connection-editor / inline-size;
	}
	.model-row {
		display: grid;
		grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr) minmax(5rem, 0.65fr) 2rem;
		align-items: center;
		gap: 0.5rem;
	}
	.connection-editor.direct .model-row {
		grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr) 2rem;
	}
	.model-mobile-label {
		display: none;
	}
	@container connection-editor (max-width: 460px) {
		.model-mobile-label {
			display: block;
			margin-bottom: 0.25rem;
			font-size: 0.75rem;
			color: var(--color-gray-500);
		}
		.model-columns {
			display: none;
		}
		.model-row,
		.connection-editor.direct .model-row {
			grid-template-columns: minmax(0, 1fr) 2rem;
		}
		.model-id {
			grid-column: 1;
			grid-row: 1;
		}
		.model-name {
			grid-column: 1;
			grid-row: 2;
		}
		.model-provider {
			grid-column: 1;
			grid-row: 3;
		}
	}
</style>
