<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { createEventDispatcher, onMount, getContext } from 'svelte';

	const dispatch = createEventDispatcher();

	import { getOpenAIConfig, updateOpenAIConfig } from '$lib/apis/openai';
	import { getModels as _getModels, getBackendConfig } from '$lib/apis';
	import { getConnectionsConfig, setConnectionsConfig } from '$lib/apis/configs';

	import { config, models, user } from '$lib/stores';

	import Switch from '$lib/components/common/Switch.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Plus from '$lib/components/icons/Plus.svelte';

	import APIConnection from './Connections/APIConnection.svelte';
	import WebToolsConnection from './Connections/WebToolsConnection.svelte';
	import AddConnectionModal from '$lib/components/AddConnectionModal.svelte';
	import type { ModelConnection, ModelConnectionConfig } from '$lib/utils/model-connections';
	import { CONNECTION_API_ORDER, connectionApiType, connectionApiLabel, groupModelConnections, splitModelConnectionGroup } from '$lib/utils/model-connections';

	const i18n = getContext('i18n');

	const getModels = async () => {
		const models = await _getModels(localStorage.token, false, true);
		return models;
	};

	let OPENAI_API_KEYS = [''];
	let OPENAI_API_BASE_URLS = [''];
	let OPENAI_API_CONFIGS: Record<string, ModelConnectionConfig> = {};
	$: groupedConnections = groupModelConnections(OPENAI_API_BASE_URLS.map((url, index) => ({
		url, key: OPENAI_API_KEYS[index] ?? '', config: OPENAI_API_CONFIGS[index] ?? {}
	})));
	$: connectionGroups = [
		...new Set(
			groupedConnections.map(({ connection }) => connectionApiType(connection.config.api_type))
		)
	].sort((a, b) => {
		const rank = (api: string) => {
			const index = CONNECTION_API_ORDER.indexOf(api);
			return index < 0 ? CONNECTION_API_ORDER.length : index;
		};
		return rank(a) - rank(b);
	}).map((api) => ({
		api,
		connections: groupedConnections.filter(({ connection }) => connectionApiType(connection.config.api_type) === api)
	}));

	let ENABLE_OPENAI_API: null | boolean = null;

	let connectionsConfig = null;

	let showAddAPIConnectionModal = false;
	let saving = false;
	let webToolsConnection: WebToolsConnection;

	const updateOpenAIHandler = async (
		next = {
			urls: OPENAI_API_BASE_URLS,
			keys: OPENAI_API_KEYS,
			configs: OPENAI_API_CONFIGS
		}
	) => {
		if (ENABLE_OPENAI_API === null) return;
		saving = true;
		try {
			const urls = next.urls.map((url) => url.trim().replace(/\/+$/, ''));
			const keys = urls.map((_, index) => next.keys[index] ?? '');
			await updateOpenAIConfig(localStorage.token, {
				ENABLE_OPENAI_API,
				OPENAI_API_BASE_URLS: urls,
				OPENAI_API_KEYS: keys,
				OPENAI_API_CONFIGS: next.configs
			});
			OPENAI_API_BASE_URLS = urls;
			OPENAI_API_KEYS = keys;
			OPENAI_API_CONFIGS = next.configs;
			void webToolsConnection?.refreshConnections().catch((error) => toast.error(String(error)));
			toast.success($i18n.t('Connections settings updated'));
			void getModels()
				.then((nextModels) => models.set(nextModels))
				.catch((error) => toast.error(String(error)));
		} finally {
			saving = false;
		}
	};

	const updateConnectionsHandler = async () => {
		const res = await setConnectionsConfig(localStorage.token, connectionsConfig).catch((error) => {
			toast.error(`${error}`);
		});

		if (res) {
			toast.success($i18n.t('Connections settings updated'));
			await models.set(await getModels());
			await config.set(await getBackendConfig());
		}
	};

	const addAPIConnectionHandler = (connection: ModelConnection) =>
		updateOpenAIHandler({
			urls: [...OPENAI_API_BASE_URLS, connection.url],
			keys: [...OPENAI_API_KEYS, connection.key],
			configs: { ...OPENAI_API_CONFIGS, [OPENAI_API_BASE_URLS.length]: connection.config }
		});

	const editAPIConnectionHandler = (indices: number[], connection: ModelConnection) => {
		const updates = splitModelConnectionGroup(indices, connection);
		return updateOpenAIHandler({
			urls: OPENAI_API_BASE_URLS.map((url, at) => updates.get(at)?.url ?? url),
			keys: OPENAI_API_KEYS.map((key, at) => updates.get(at)?.key ?? key),
			configs: { ...OPENAI_API_CONFIGS, ...Object.fromEntries([...updates].map(([index, value]) => [index, value.config])) }
		});
	};

	const deleteAPIConnectionHandler = (indices: number[]) =>
		updateOpenAIHandler({
			urls: OPENAI_API_BASE_URLS.filter((_, at) => !indices.includes(at)),
			keys: OPENAI_API_KEYS.filter((_, at) => !indices.includes(at)),
			configs: Object.fromEntries(
				OPENAI_API_BASE_URLS.map((_, at) => OPENAI_API_CONFIGS[at])
					.filter((_, at) => !indices.includes(at))
					.map((config, at) => [at, config])
			)
		});

	onMount(async () => {
		if ($user?.role === 'admin') {
			const [openaiConfig, connectionSettings] = await Promise.all([
				getOpenAIConfig(localStorage.token),
				getConnectionsConfig(localStorage.token)
			]);
			connectionsConfig = connectionSettings;

			ENABLE_OPENAI_API = openaiConfig.ENABLE_OPENAI_API;

			OPENAI_API_BASE_URLS = openaiConfig.OPENAI_API_BASE_URLS;
			OPENAI_API_KEYS = openaiConfig.OPENAI_API_KEYS;
			OPENAI_API_CONFIGS = openaiConfig.OPENAI_API_CONFIGS;

			if (ENABLE_OPENAI_API) {
				// get url and idx
				for (const [idx, url] of OPENAI_API_BASE_URLS.entries()) {
					if (!OPENAI_API_CONFIGS[idx]) {
						// Legacy support, url as key
						OPENAI_API_CONFIGS[idx] = OPENAI_API_CONFIGS[url] || {};
					}
				}
			}
		}
	});

	const submitHandler = async () => {
		try {
			await updateOpenAIHandler();
			dispatch('save');
			await config.set(await getBackendConfig());
		} catch (error) {
			toast.error(String(error));
		}
	};
</script>

<AddConnectionModal bind:show={showAddAPIConnectionModal} onSubmit={addAPIConnectionHandler} />

<div class="flex min-w-0 min-h-0 flex-col h-full justify-between text-sm">
	<fieldset
		disabled={saving}
		class="min-w-0 min-h-0 flex-1 overflow-y-auto overflow-x-hidden scrollbar-hidden p-0"
	>
		{#if ENABLE_OPENAI_API !== null && connectionsConfig !== null}
			<div class="mb-3.5">
				<div class="text-base font-medium mt-0.5 mb-2.5">{$i18n.t('General')}</div>

				<hr class=" border-gray-100/30 dark:border-gray-850/30 my-2" />

				<div class="my-2">
					<div class="mt-2 space-y-2">
						<div class="settings-hover-row flex justify-between items-center text-sm">
							<div class="font-medium">{$i18n.t('Model Connections')}</div>

							<div class="flex items-center">
								<div class="">
									<Switch
										bind:state={ENABLE_OPENAI_API}
										on:change={async () => {
											void submitHandler();
										}}
									/>
								</div>
							</div>
						</div>

						{#if ENABLE_OPENAI_API}
							<div class="">
								<div class="flex justify-between items-center">
									<div class="font-medium text-xs">{$i18n.t('Connections')}</div>

									<Tooltip content={$i18n.t(`Add Connection`)}>
										<button
											class="px-1"
											on:click={() => {
												showAddAPIConnectionModal = true;
											}}
											type="button"
										>
											<Plus />
										</button>
									</Tooltip>
								</div>

								<div class="flex min-w-0 flex-col gap-4 mt-2">
									{#each connectionGroups as group (group.api)}
										<section class="min-w-0" aria-label={connectionApiLabel(group.api)}>
											<h3 class="mb-1.5 text-xs font-medium text-gray-500">
												{connectionApiLabel(group.api)}
											</h3>
											<div class="min-w-0 space-y-1.5">
												{#each group.connections as { indices, connection } (indices[0])}
													<APIConnection
														index={indices[0]}
														url={connection.url}
														key={connection.key}
														config={connection.config}
														onSubmit={(value) => editAPIConnectionHandler(indices, value)}
														onDelete={() => deleteAPIConnectionHandler(indices)}
													/>
												{/each}
											</div>
										</section>
									{/each}
								</div>
							</div>
						{/if}
					</div>
				</div>

				<div class="my-2">
					<div class="settings-hover-row flex justify-between items-center text-sm">
						<div class=" text-xs font-medium">{$i18n.t('Cache Base Model List')}</div>

						<div class="flex items-center">
							<div class="">
								<Switch
									bind:state={connectionsConfig.ENABLE_BASE_MODELS_CACHE}
									on:change={async () => {
										updateConnectionsHandler();
									}}
								/>
							</div>
						</div>
					</div>

					<div class="mt-1 text-xs text-gray-400 dark:text-gray-500">
						{$i18n.t(
							'Base Model List Cache speeds up access by fetching base models only at startup or on settings save—faster, but may not show recent base model changes.'
						)}
					</div>
				</div>
			</div>
			<div class="mb-3.5">
				<h3 class="mb-1.5 text-xs font-medium text-gray-500">Web_tool</h3>
				<WebToolsConnection bind:this={webToolsConnection} />
			</div>
		{:else}
			<div class="flex h-full justify-center">
				<div class="my-auto">
					<Spinner className="size-6" />
				</div>
			</div>
		{/if}
	</fieldset>

	<div class="flex justify-end pt-3 text-sm font-medium">
		<button
			class="px-3.5 py-1.5 text-sm font-medium bg-black hover:bg-gray-900 text-white dark:bg-white dark:text-black dark:hover:bg-gray-100 transition rounded-full"
			type="button"
			disabled={saving}
			on:click={submitHandler}
		>
			{$i18n.t('Save')}
		</button>
	</div>
</div>
