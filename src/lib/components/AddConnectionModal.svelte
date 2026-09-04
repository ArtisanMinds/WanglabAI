<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { getContext, onMount } from 'svelte';
	const i18n = getContext('i18n');

	import { settings } from '$lib/stores';
	import { verifyOpenAIConnection } from '$lib/apis/openai';

	import Modal from '$lib/components/common/Modal.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';
	import Minus from '$lib/components/icons/Minus.svelte';
	import SensitiveInput from '$lib/components/common/SensitiveInput.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Switch from '$lib/components/common/Switch.svelte';
	import Tags from './common/Tags.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import Textarea from './common/Textarea.svelte';

	type ConnectionModel = {
		id: string;
		name: string;
		family?: string;
		catalogProvider?: string;
		contextWindow?: number;
		maxTokens?: number;
	};

	export let onSubmit: (connection: unknown) => Promise<void> | void = () => {};
	export let onDelete: () => void = () => {};

	export let show = false;
	export let edit = false;

	export let direct = false;

	export let connection = null;

	let url = '';
	let key = '';
	let auth_type = 'bearer';

	let connectionType = 'external';

	let enable = true;
	let apiType = 'openai';

	let headers = '';

	let tags = [];

	let modelId = '';
	let modelName = '';
	let catalogProvider = '';
	let modelContextWindow = '';
	let modelMaxTokens = '';
	let modelIds: ConnectionModel[] = [];

	let loading = false;

	const normalizedCatalogProvider = (value: unknown) => {
		const provider = String(value ?? '')
			.trim()
			.toLowerCase()
			.replaceAll('_', '-');
		return (
			{
				claude: 'anthropic',
				'deepseek-ai': 'deepseek',
				'deepseek-official': 'deepseek',
				gemini: 'google',
				chatgpt: 'openai',
				gpt: 'openai',
				grok: 'xai'
			}[provider] ?? provider
		);
	};

	const normalizedProtocol = (value: unknown) => {
		const protocol = String(value ?? '')
			.trim()
			.toLowerCase()
			.replaceAll('_', '-');
		return (
			{
				'': 'openai-completions',
				openai: 'openai-completions',
				chat: 'openai-completions',
				'chat-completions': 'openai-completions',
				responses: 'openai-responses',
				response: 'openai-responses',
				'openai-response': 'openai-responses',
				anthropic: 'anthropic-messages',
				messages: 'anthropic-messages',
				'anthropic-message': 'anthropic-messages',
				gemini: 'google-generative-ai',
				google: 'google-generative-ai',
				'gemini-content': 'google-generative-ai'
			}[protocol] ?? protocol
		);
	};

	const normalizedApiType = (value: unknown) => {
		switch (normalizedProtocol(value)) {
			case 'openai-responses':
				return 'responses';
			case 'anthropic-messages':
				return 'anthropic';
			case 'google-generative-ai':
				return 'gemini';
			default:
				return 'openai';
		}
	};

	const normalizedModel = (
		idValue: unknown,
		nameValue?: unknown,
		familyValue?: unknown,
		catalogProviderValue?: unknown,
		contextWindowValue?: unknown,
		maxTokensValue?: unknown
	) => {
		const id = String(idValue ?? '')
			.split(',', 1)[0]
			.trim();
		if (!id) return null;
		const name = String(nameValue ?? '').trim() || id;
		const family = String(familyValue ?? '').trim();
		const provider = normalizedCatalogProvider(catalogProviderValue);
		const contextWindow = Number(contextWindowValue);
		const maxTokens = Number(maxTokensValue);
		return {
			id,
			name,
			...(family ? { family } : {}),
			...(provider ? { catalogProvider: provider } : {}),
			...(Number.isSafeInteger(contextWindow) && contextWindow > 0 ? { contextWindow } : {}),
			...(Number.isSafeInteger(maxTokens) && maxTokens > 0 ? { maxTokens } : {})
		} satisfies ConnectionModel;
	};

	const legacyModel = (value: unknown, legacyApiType: string) => {
		if (value && typeof value === 'object' && !Array.isArray(value)) {
			const entry = value as Record<string, unknown>;
			return normalizedModel(
				entry.id ?? entry.model,
				entry.name ?? entry.display_name,
				entry.family ?? entry.provider_family,
				entry.catalogProvider ?? entry.catalog_provider,
				entry.contextWindow ?? entry.context_window ?? entry.context_length,
				entry.maxTokens ?? entry.max_tokens ?? entry.max_output_tokens
			);
		}
		const parts = String(value ?? '')
			.split(';')
			.map((part) => part.trim())
			.filter(Boolean);
		if (parts.length === 0) return null;
		const upstreamIndex = legacyApiType === 'mix_think' && parts.length >= 3 ? 1 : parts.length - 1;
		return normalizedModel(
			parts[upstreamIndex],
			parts.length > 1 ? parts[0] : parts[upstreamIndex],
			undefined,
			undefined,
			undefined
		);
	};

	const readModels = (config: Record<string, unknown> | null | undefined) => {
		const structured = config?.models;
		if (structured && typeof structured === 'object' && !Array.isArray(structured)) {
			return Object.entries(structured as Record<string, unknown>)
				.map(([id, value]) => {
					const entry =
						value && typeof value === 'object' ? (value as Record<string, unknown>) : {};
					return normalizedModel(
						id,
						entry.name,
						entry.family ?? entry.provider_family,
						entry.catalogProvider ?? entry.catalog_provider,
						entry.contextWindow ?? entry.context_window ?? entry.context_length,
						entry.maxTokens ?? entry.max_tokens ?? entry.max_output_tokens
					);
				})
				.filter((entry): entry is ConnectionModel => entry !== null);
		}
		const legacy = Array.isArray(config?.models)
			? config.models
			: Array.isArray(config?.model_ids)
				? config.model_ids
				: [];
		const legacyApiType = String(config?.api_type ?? '');
		return legacy
			.map((value) => legacyModel(value, legacyApiType))
			.filter((entry): entry is ConnectionModel => entry !== null);
	};

	const upsertModel = (models: ConnectionModel[], model: ConnectionModel) => [
		...models.filter((entry) => entry.id !== model.id),
		model
	];

	const getNormalizedModels = () => {
		const draft = normalizedModel(
			modelId,
			modelName,
			undefined,
			catalogProvider,
			modelContextWindow,
			modelMaxTokens
		);
		return draft ? upsertModel(modelIds, draft) : [...modelIds];
	};

	const serializeModels = (models: ConnectionModel[]) =>
		Object.fromEntries(
			models.map(({ id, name, family, catalogProvider, contextWindow, maxTokens }) => [
				id,
				{
					name,
					...(family ? { family } : {}),
					...(catalogProvider ? { catalogProvider } : {}),
					...(contextWindow ? { contextWindow } : {}),
					...(maxTokens ? { maxTokens } : {})
				}
			])
		);

	const interfaceLabel = (connectionApiType: string) => {
		switch (normalizedProtocol(connectionApiType)) {
			case 'openai-responses':
				return $i18n.t('Responses API');
			case 'anthropic-messages':
				return $i18n.t('Claude Message');
			case 'google-generative-ai':
				return $i18n.t('Google Gemini');
			default:
				return $i18n.t('Chat Completions');
		}
	};

	const verifyOpenAIHandler = async () => {
		url = normalizeConnectionUrl(url);

		let _headers = null;

		if (headers) {
			try {
				_headers = JSON.parse(headers);
				if (typeof _headers !== 'object' || Array.isArray(_headers)) {
					_headers = null;
					throw new Error('Headers must be a valid JSON object');
				}
				headers = JSON.stringify(_headers, null, 2);
			} catch {
				toast.error($i18n.t('Headers must be a valid JSON object'));
				return;
			}
		}

		const res = await verifyOpenAIConnection(
			localStorage.token,
			{
				url,
				key,
				config: {
					auth_type,
					...(_headers ? { headers: _headers } : {}),
					...(apiType ? { api_type: apiType } : {})
				}
			},
			direct
		).catch((error) => {
			toast.error(`${error}`);
		});

		if (res) {
			toast.success($i18n.t('Server connection verified'));
		}
	};

	const addModelHandler = () => {
		const model = normalizedModel(
			modelId,
			modelName,
			undefined,
			catalogProvider,
			modelContextWindow,
			modelMaxTokens
		);
		if (model) {
			modelIds = upsertModel(modelIds, model);
			modelId = '';
			modelName = '';
			catalogProvider = '';
			modelContextWindow = '';
			modelMaxTokens = '';
		}
	};

	const normalizeConnectionUrl = (input: string) => {
		return (input || '').trim().replace(/\/+$/, '');
	};

	$: modelIdPlaceholder =
		apiType === 'gemini'
			? 'gemini-3.7-flash'
			: apiType === 'anthropic'
				? 'claude-sonnet-4-6'
				: apiType === 'responses'
					? 'gpt-5.6'
					: $i18n.t('Provider model ID');

	const submitHandler = async () => {
		loading = true;

		if (!url) {
			loading = false;
			toast.error($i18n.t('URL is required'));
			return;
		}

		if (headers) {
			try {
				const _headers = JSON.parse(headers);
				if (typeof _headers !== 'object' || Array.isArray(_headers)) {
					throw new Error('Headers must be a valid JSON object');
				}
				headers = JSON.stringify(_headers, null, 2);
			} catch {
				loading = false;
				toast.error($i18n.t('Headers must be a valid JSON object'));
				return;
			}
		}

		url = normalizeConnectionUrl(url);
		modelIds = getNormalizedModels();

		const connection = {
			url,
			key,
			config: {
				enable: enable,
				tags: tags,
				models: serializeModels(modelIds),
				connection_type: connectionType,
				auth_type,
				headers: headers ? JSON.parse(headers) : undefined,
				api_type: apiType
			}
		};

		try {
			await onSubmit(connection);

			show = false;
			url = '';
			key = '';
			auth_type = 'bearer';
			connectionType = 'external';
			enable = true;
			apiType = 'openai';
			headers = '';
			tags = [];
			modelId = '';
			modelName = '';
			catalogProvider = '';
			modelContextWindow = '';
			modelMaxTokens = '';
			modelIds = [];
		} finally {
			loading = false;
		}
	};

	const init = () => {
		if (connection) {
			url = connection.url;
			key = connection.key;

			auth_type = connection.config.auth_type ?? 'bearer';
			headers = connection.config?.headers
				? JSON.stringify(connection.config.headers, null, 2)
				: '';

			enable = connection.config?.enable ?? true;
			tags = connection.config?.tags ?? [];
			connectionType = connection.config?.connection_type ?? 'external';
			apiType = normalizedApiType(connection.config?.api_type);
			modelIds = readModels(connection.config);
			catalogProvider = '';
			modelContextWindow = '';
			modelMaxTokens = '';
		}
	};

	$: if (show) {
		init();
	}

	onMount(() => {
		init();
	});
</script>

<Modal size="sm" bind:show>
	<div>
		<div class=" flex justify-between dark:text-gray-100 px-5 pt-4 pb-1.5">
			<h1 class="text-lg font-medium self-center font-primary">
				{#if edit}
					{$i18n.t('Edit Connection')}
				{:else}
					{$i18n.t('Add Connection')}
				{/if}
			</h1>
			<button
				class="self-center"
				aria-label={$i18n.t('Close modal')}
				on:click={() => {
					show = false;
				}}
			>
				<XMark className={'size-5'} />
			</button>
		</div>

		<div class="flex flex-col md:flex-row w-full px-4 pb-4 md:space-x-4 dark:text-gray-200">
			<div class=" flex flex-col w-full sm:flex-row sm:justify-center sm:space-x-6">
				<form
					class="flex flex-col w-full"
					on:submit={(e) => {
						e.preventDefault();
						submitHandler();
					}}
				>
					<div class="px-1">
						<div class="flex gap-2 mt-1.5">
							<div class="flex flex-col w-full">
								<label
									for="url-input"
									class={`mb-0.5 text-xs text-gray-500
								${($settings?.highContrastMode ?? false) ? 'text-gray-800 dark:text-gray-100' : ''}`}
									>{$i18n.t('URL')}</label
								>

								<div class="flex-1">
									<input
										id="url-input"
										class={`w-full text-sm bg-transparent ${($settings?.highContrastMode ?? false) ? 'placeholder:text-gray-700 dark:placeholder:text-gray-100' : 'outline-hidden placeholder:text-gray-300 dark:placeholder:text-gray-700'}`}
										type="text"
										bind:value={url}
										placeholder={$i18n.t('API Base URL')}
										autocomplete="off"
										list="suggestions"
										required
									/>

									<datalist id="suggestions">
										<option value="http://host.docker.internal:4433/v1"></option>
										<option value="https://api.openai.com"></option>
										<option value="https://api.anthropic.com"></option>
										<option value="https://generativelanguage.googleapis.com"></option>
										<option value="https://api.mistral.ai"></option>
										<option value="https://api.groq.com/openai"></option>
										<option value="https://openrouter.ai/api"></option>
										<option value="https://api.x.ai"></option>
									</datalist>
								</div>
							</div>

							<Tooltip content={$i18n.t('Verify Connection')} className="self-end -mb-1">
								<button
									class="self-center p-1 bg-transparent hover:bg-gray-100 dark:hover:bg-gray-850 rounded-lg transition"
									on:click={() => {
										verifyOpenAIHandler();
									}}
									type="button"
									aria-label={$i18n.t('Verify Connection')}
								>
									<svg
										xmlns="http://www.w3.org/2000/svg"
										viewBox="0 0 20 20"
										fill="currentColor"
										aria-hidden="true"
										class="w-4 h-4"
									>
										<path
											fill-rule="evenodd"
											d="M15.312 11.424a5.5 5.5 0 01-9.201 2.466l-.312-.311h2.433a.75.75 0 000-1.5H3.989a.75.75 0 00-.75.75v4.242a.75.75 0 001.5 0v-2.43l.31.31a7 7 0 0011.712-3.138.75.75 0 00-1.449-.39zm1.23-3.723a.75.75 0 00.219-.53V2.929a.75.75 0 00-1.5 0V5.36l-.31-.31A7 7 0 003.239 8.188a.75.75 0 101.448.389A5.5 5.5 0 0113.89 6.11l.311.31h-2.432a.75.75 0 000 1.5h4.243a.75.75 0 00.53-.219z"
											clip-rule="evenodd"
										/>
									</svg>
								</button>
							</Tooltip>

							<div class="flex flex-col shrink-0 self-end">
								<label class="sr-only" for="toggle-connection"
									>{$i18n.t('Toggle whether current connection is active.')}</label
								>
								<Tooltip content={enable ? $i18n.t('Enabled') : $i18n.t('Disabled')}>
									<Switch id="toggle-connection" bind:state={enable} />
								</Tooltip>
							</div>
						</div>

						<div class="flex gap-2 mt-2">
							<div class="flex flex-col w-full">
								<label
									for="select-bearer-or-session"
									class={`text-xs ${($settings?.highContrastMode ?? false) ? 'text-gray-800 dark:text-gray-100' : 'text-gray-500'}`}
									>{$i18n.t('Auth')}</label
								>

								<div class="flex gap-2">
									<div class="flex-shrink-0 self-start">
										<select
											id="select-bearer-or-session"
											class={`dark:bg-gray-900 w-full text-sm bg-transparent pr-5 ${($settings?.highContrastMode ?? false) ? 'placeholder:text-gray-700 dark:placeholder:text-gray-100' : 'outline-hidden placeholder:text-gray-300 dark:placeholder:text-gray-700'}`}
											bind:value={auth_type}
										>
											<option value="none">{$i18n.t('None')}</option>
											<option value="bearer">{$i18n.t('Bearer')}</option>

											<option value="session">{$i18n.t('Session')}</option>
											{#if !direct}
												<option value="system_oauth">{$i18n.t('OAuth')}</option>
											{/if}
										</select>
									</div>

									<div class="flex flex-1 items-center">
										{#if auth_type === 'bearer'}
											<SensitiveInput
												bind:value={key}
												placeholder={$i18n.t('API Key')}
												required={false}
											/>
										{:else if auth_type === 'none'}
											<div
												class={`text-xs self-center translate-y-[1px] ${($settings?.highContrastMode ?? false) ? 'text-gray-800 dark:text-gray-100' : 'text-gray-500'}`}
											>
												{$i18n.t('No authentication')}
											</div>
										{:else if auth_type === 'session'}
											<div
												class={`text-xs self-center translate-y-[1px] ${($settings?.highContrastMode ?? false) ? 'text-gray-800 dark:text-gray-100' : 'text-gray-500'}`}
											>
												{$i18n.t('Forwards system user session credentials to authenticate')}
											</div>
										{:else if auth_type === 'system_oauth'}
											<div
												class={`text-xs self-center translate-y-[1px] ${($settings?.highContrastMode ?? false) ? 'text-gray-800 dark:text-gray-100' : 'text-gray-500'}`}
											>
												{$i18n.t('Forwards system user OAuth access token to authenticate')}
											</div>
										{/if}
									</div>
								</div>
							</div>
						</div>

						{#if !direct}
							<div class="flex gap-2 mt-2">
								<div class="flex flex-col w-full">
									<label
										for="headers-input"
										class={`mb-0.5 text-xs text-gray-500
								${($settings?.highContrastMode ?? false) ? 'text-gray-800 dark:text-gray-100' : ''}`}
										>{$i18n.t('Headers')}</label
									>

									<div class="flex-1">
										<Tooltip
											content={$i18n.t(
												'Enter additional headers in JSON format (e.g. {"X-Custom-Header": "value"}'
											)}
										>
											<Textarea
												className="w-full text-sm outline-hidden"
												bind:value={headers}
												placeholder={$i18n.t('Enter additional headers in JSON format')}
												required={false}
												minSize={30}
											/>
										</Tooltip>
									</div>
								</div>
							</div>
						{/if}

						{#if !direct}
							<div class="flex flex-row justify-between items-center w-full mt-1">
								<label
									for="api-type-toggle"
									class={`mb-0.5 text-xs text-gray-500
							${($settings?.highContrastMode ?? false) ? 'text-gray-800 dark:text-gray-100' : ''}`}
									>{$i18n.t('Connection API format')}</label
								>

								<select
									bind:value={apiType}
									id="api-type-toggle"
									class="bg-transparent pr-5 text-xs text-gray-700 outline-hidden dark:bg-gray-900 dark:text-gray-300"
								>
									<option value="openai">{$i18n.t('Chat Completions')}</option>
									<option value="responses">{$i18n.t('Responses API')}</option>
									<option value="anthropic">{$i18n.t('Claude Message')}</option>
									<option value="gemini">{$i18n.t('Google Gemini')} v1beta</option>
								</select>
							</div>
						{/if}

						<div class="flex flex-col w-full mt-2">
							<div class="mb-1 flex justify-between">
								<div
									class={`mb-0.5 text-xs text-gray-500
								${($settings?.highContrastMode ?? false) ? 'text-gray-800 dark:text-gray-100' : ''}`}
								>
									{$i18n.t('Models')}
								</div>
							</div>

							{#if modelIds.length > 0}
								<ul class="flex flex-col">
									{#each modelIds as model, modelIdx}
										<li class=" flex gap-2 w-full justify-between items-center">
											<div class="min-w-0 flex-1 py-1 rounded-lg">
												<div class="truncate text-sm">{model.name}</div>
												<div class="truncate text-[11px] text-gray-500 dark:text-gray-400">
													{model.id}
												</div>
												<div class="truncate text-[10px] text-gray-400 dark:text-gray-500">
													{interfaceLabel(apiType)}{model.contextWindow
														? ` · ${$i18n.t('Context window')} ${model.contextWindow.toLocaleString()}`
														: ''}{model.maxTokens
														? ` · ${$i18n.t('Maximum output tokens')} ${model.maxTokens.toLocaleString()}`
														: ''}{model.catalogProvider ? ` · DSH ${model.catalogProvider}` : ''}
												</div>
											</div>
											<div class="shrink-0">
												<button
													aria-label={$i18n.t(`Remove {{MODELID}} from list.`, {
														MODELID: model.id
													})}
													type="button"
													on:click={() => {
														modelIds = modelIds.filter((_, idx) => idx !== modelIdx);
													}}
												>
													<Minus strokeWidth="2" className="size-3.5" />
												</button>
											</div>
										</li>
									{/each}
								</ul>
							{/if}
						</div>

						{#if modelIds.length === 0}
							<div class="text-gray-500 text-xs text-center py-2 px-10">
								{$i18n.t('Leave empty to include all models from "{{url}}/models" endpoint', {
									url: url
								})}
							</div>
						{/if}

						<div class="flex gap-2 w-full justify-between items-center">
							<div class="grid min-w-0 flex-1 grid-cols-1 sm:grid-cols-2 gap-x-3 gap-y-2 py-1">
								<label
									class="flex min-w-0 flex-col gap-0.5 text-[11px] text-gray-500"
									for="add-model-id-input"
								>
									{$i18n.t('Upstream model ID')}
									<input
										class="w-full min-w-0 bg-transparent text-sm text-gray-900 outline-hidden placeholder:text-gray-300 dark:text-gray-100 dark:placeholder:text-gray-700"
										bind:value={modelId}
										id="add-model-id-input"
										list={apiType === 'responses' ? 'responses-model-ids' : undefined}
										placeholder={modelIdPlaceholder}
									/>
								</label>
								<label
									class="flex min-w-0 flex-col gap-0.5 text-[11px] text-gray-500"
									for="add-model-name-input"
								>
									{$i18n.t('Mapped display name')}
									<input
										class="w-full min-w-0 bg-transparent text-sm text-gray-900 outline-hidden placeholder:text-gray-300 dark:text-gray-100 dark:placeholder:text-gray-700"
										bind:value={modelName}
										id="add-model-name-input"
										placeholder={$i18n.t('Same as upstream ID')}
									/>
								</label>
								<label
									class="flex min-w-0 flex-col gap-0.5 text-[11px] text-gray-500"
									for="add-model-output-input"
								>
									{$i18n.t('Maximum output tokens')}
									<input
										class="w-full min-w-0 bg-transparent text-sm text-gray-900 outline-hidden placeholder:text-gray-300 dark:text-gray-100 dark:placeholder:text-gray-700"
										bind:value={modelMaxTokens}
										id="add-model-output-input"
										type="number"
										min="1"
										step="1"
										placeholder={$i18n.t('Use DSH catalog default')}
									/>
								</label>
								<label
									class="flex min-w-0 flex-col gap-0.5 text-[11px] text-gray-500"
									for="add-model-context-input"
								>
									{$i18n.t('Context window')}
									<input
										class="w-full min-w-0 bg-transparent text-sm text-gray-900 outline-hidden placeholder:text-gray-300 dark:text-gray-100 dark:placeholder:text-gray-700"
										bind:value={modelContextWindow}
										id="add-model-context-input"
										type="number"
										min="1"
										step="1"
										placeholder={$i18n.t('Use DSH catalog default')}
									/>
								</label>
								<label
									class="flex min-w-0 flex-col gap-0.5 text-[11px] text-gray-500"
									for="add-model-provider-input"
								>
									{$i18n.t('DSH catalog provider')}
									<input
										class="w-full min-w-0 bg-transparent text-sm text-gray-900 outline-hidden placeholder:text-gray-300 dark:text-gray-100 dark:placeholder:text-gray-700"
										bind:value={catalogProvider}
										id="add-model-provider-input"
										list="dsh-provider-ids"
										placeholder={$i18n.t('Optional')}
									/>
								</label>
								<datalist id="dsh-provider-ids">
									<option value="anthropic"></option>
									<option value="deepseek"></option>
									<option value="google"></option>
									<option value="openai"></option>
									<option value="xai"></option>
									<option value="qwen-token-plan"></option>
								</datalist>
								{#if apiType === 'responses'}
									<datalist id="responses-model-ids">
										<option value="gpt-5.6"></option>
										<option value="grok-4.6"></option>
									</datalist>
								{/if}
							</div>
							<div class="shrink-0">
								<button
									type="button"
									aria-label={$i18n.t('Add')}
									on:click={() => {
										addModelHandler();
									}}
								>
									<Plus className="size-3.5" strokeWidth="2" />
								</button>
							</div>
						</div>
					</div>

					<div class="flex gap-2 mt-2">
						<div class="flex flex-col w-full">
							<div
								class={`mb-0.5 text-xs text-gray-500
								${($settings?.highContrastMode ?? false) ? 'text-gray-800 dark:text-gray-100' : ''}`}
							>
								{$i18n.t('Tags')}
							</div>

							<div class="flex-1 mt-0.5">
								<Tags
									bind:tags
									on:add={(e) => {
										tags = [
											...tags,
											{
												name: e.detail
											}
										];
									}}
									on:delete={(e) => {
										tags = tags.filter((tag) => tag.name !== e.detail);
									}}
								/>
							</div>
						</div>
					</div>

					<div class="flex justify-end pt-3 text-sm font-medium gap-1.5">
						{#if edit}
							<button
								class="px-3.5 py-1.5 text-sm font-medium dark:bg-black dark:hover:bg-gray-900 dark:text-white bg-white text-black hover:bg-gray-100 transition rounded-full flex flex-row space-x-1 items-center"
								type="button"
								on:click={() => {
									onDelete();
									show = false;
								}}
							>
								{$i18n.t('Delete')}
							</button>
						{/if}

						<button
							class="px-3.5 py-1.5 text-sm font-medium bg-black hover:bg-gray-900 text-white dark:bg-white dark:text-black dark:hover:bg-gray-100 transition rounded-full flex items-center gap-2 whitespace-nowrap {loading
								? ' cursor-not-allowed'
								: ''}"
							type="submit"
							disabled={loading}
						>
							{$i18n.t('Save')}

							{#if loading}
								<span class="shrink-0">
									<Spinner />
								</span>
							{/if}
						</button>
					</div>
				</form>
			</div>
		</div>
	</div>
</Modal>
