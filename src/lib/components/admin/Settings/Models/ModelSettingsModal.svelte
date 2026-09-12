<script>
	import { toast } from 'svelte-sonner';

	import { getContext } from 'svelte';
	const i18n = getContext('i18n');

	import { models } from '$lib/stores';
	import { getModels, invalidateModelsCache } from '$lib/apis';
	import { DEFAULT_CAPABILITIES, LEGACY_REASONING_FIELDS } from '$lib/constants';
	import { deleteAllModels } from '$lib/apis/models';
	import { getModelsConfig, setModelsConfig } from '$lib/apis/configs';
	import { getTaskConfig, updateTaskConfig } from '$lib/apis/tasks';

	import Modal from '$lib/components/common/Modal.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ModelGroups from './ModelGroups.svelte';
	import TitleGeneration from './TitleGeneration.svelte';
	import { collectModelGroups } from '$lib/utils/model-groups';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import ChevronUp from '$lib/components/icons/ChevronUp.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import ModelSelector from './ModelSelector.svelte';
	import AdvancedParams from '$lib/components/chat/Settings/Advanced/AdvancedParams.svelte';

	import Capabilities from '$lib/components/workspace/Models/Capabilities.svelte';

	import AdjustmentsHorizontal from '$lib/components/icons/AdjustmentsHorizontal.svelte';
	import Eye from '$lib/components/icons/Eye.svelte';

	export let show = false;
	export let initHandler = () => {};
	export let catalog = [];

	let config = null;
	let taskConfig = null;

	let selectedTab = 'defaults';

	let defaultModelIds = [];

	let defaultPinnedModelIds = [];

	let modelIds = [];
	let modelGroups = [];
	let groupRenames = {};

	let loading = false;
	let uploadingIcon = false;
	let showResetModal = false;
	let showDefaultCapabilities = false;
	let showDefaultParams = false;

	let defaultCapabilities = {};
	let defaultParams = {};

	$: if (show) {
		init();
	}
	const init = async () => {
		[config, taskConfig] = await Promise.all([
			getModelsConfig(localStorage.token),
			getTaskConfig(localStorage.token)
		]);

		if (config?.DEFAULT_MODELS) {
			defaultModelIds = (config?.DEFAULT_MODELS).split(',').filter((id) => id);
		} else {
			defaultModelIds = [];
		}

		if (config?.DEFAULT_PINNED_MODELS) {
			defaultPinnedModelIds = (config?.DEFAULT_PINNED_MODELS).split(',').filter((id) => id);
		} else {
			defaultPinnedModelIds = [];
		}

		const modelOrderList = config.MODEL_ORDER_LIST || [];
		const allModelIds = catalog.map((model) => model.id);

		// Create a Set for quick lookup of ordered IDs
		const orderedSet = new Set(modelOrderList);

		modelIds = [
			// Add all IDs from MODEL_ORDER_LIST that exist in allModelIds
			...modelOrderList.filter((id) => orderedSet.has(id) && allModelIds.includes(id)),
			// Add remaining IDs not in MODEL_ORDER_LIST, sorted alphabetically
			...allModelIds.filter((id) => !orderedSet.has(id)).sort((a, b) => a.localeCompare(b))
		];

		modelGroups = collectModelGroups(catalog, config.MODEL_GROUPS ?? []);
		groupRenames = {};

		const savedMeta = config?.DEFAULT_MODEL_METADATA;
		if (savedMeta && Object.keys(savedMeta).length > 0) {
			defaultCapabilities = savedMeta.capabilities ?? { ...DEFAULT_CAPABILITIES };
		} else {
			defaultCapabilities = { ...DEFAULT_CAPABILITIES };
		}
		defaultParams = { ...(config?.DEFAULT_MODEL_PARAMS ?? {}) };
		delete defaultParams.system;
		delete defaultParams.function_calling;
		for (const key of LEGACY_REASONING_FIELDS) delete defaultParams[key];
	};
	const submitHandler = async () => {
		loading = true;
		try {
			const metadata = { capabilities: defaultCapabilities };

			const res = await setModelsConfig(localStorage.token, {
				DEFAULT_MODELS: defaultModelIds.join(','),
				DEFAULT_PINNED_MODELS: defaultPinnedModelIds.join(','),
				MODEL_ORDER_LIST: modelIds,
				MODEL_GROUPS: modelGroups,
				MODEL_GROUP_RENAMES: groupRenames,
				DEFAULT_MODEL_METADATA: metadata,
				DEFAULT_MODEL_PARAMS: Object.fromEntries(
					Object.entries(defaultParams).filter(
						([key, value]) =>
							!['system', 'function_calling', ...LEGACY_REASONING_FIELDS].includes(key) &&
							value !== null &&
							value !== '' &&
							value !== undefined
					)
				)
			});

			if (res) {
				await updateTaskConfig(localStorage.token, taskConfig);
				invalidateModelsCache();
				models.set(await getModels(localStorage.token));
				toast.success($i18n.t('Models configuration saved successfully'));
				await initHandler();
				show = false;
			} else {
				toast.error($i18n.t('Failed to save models configuration'));
			}
		} catch (error) {
			toast.error(
				typeof error === 'string' ? error : $i18n.t('Failed to save models configuration')
			);
		} finally {
			loading = false;
		}
	};
</script>

<ConfirmDialog
	title={$i18n.t('Reset All Models')}
	message={$i18n.t('This will delete all models including custom models and cannot be undone.')}
	bind:show={showResetModal}
	onConfirm={async () => {
		const res = deleteAllModels(localStorage.token);
		if (res) {
			toast.success($i18n.t('All models deleted successfully'));
			initHandler();
		}
	}}
/>

<Modal size="lg" bind:show>
	<div>
		<div class=" flex justify-between dark:text-gray-100 px-5 pt-4 pb-2">
			<div class=" text-lg font-medium self-center font-primary">
				{$i18n.t('Settings')}
			</div>
			<button
				class="self-center"
				on:click={() => {
					show = false;
				}}
			>
				<XMark className={'size-5'} />
			</button>
		</div>

		<div class="flex flex-col md:flex-row w-full px-4 pb-4 md:space-x-4 dark:text-gray-200">
			<div class=" flex flex-col w-full sm:flex-row sm:justify-center sm:space-x-6">
				{#if config}
					<form
						class="flex flex-col w-full"
						on:submit|preventDefault={() => {
							submitHandler();
						}}
					>
						<div class="flex flex-col lg:flex-row w-full h-full pb-2 lg:space-x-4">
							<div
								id="admin-settings-tabs-container"
								class="tabs flex flex-row overflow-x-auto gap-2.5 max-w-full lg:gap-1 lg:flex-col lg:flex-none lg:w-40 dark:text-gray-200 text-sm font-medium text-left scrollbar-none"
							>
								<button
									class="px-0.5 py-1 max-w-fit w-fit rounded-lg flex-1 lg:flex-none flex text-right transition {selectedTab ===
									'defaults'
										? ''
										: ' text-gray-500 dark:text-gray-400 hover:text-gray-900 dark:hover:text-white'}"
									on:click={() => {
										selectedTab = 'defaults';
									}}
									type="button"
								>
									<div class=" self-center mr-2">
										<AdjustmentsHorizontal />
									</div>
									<div class=" self-center">{$i18n.t('Defaults')}</div>
								</button>

								<button
									class="px-0.5 py-1 max-w-fit w-fit rounded-lg flex-1 lg:flex-none flex text-right transition {selectedTab ===
									'display'
										? ''
										: ' text-gray-500 dark:text-gray-400 hover:text-gray-900 dark:hover:text-white'}"
									on:click={() => {
										selectedTab = 'display';
									}}
									type="button"
								>
									<div class=" self-center mr-2">
										<Eye />
									</div>
									<div class=" self-center">{$i18n.t('Display')}</div>
								</button>
							</div>

							<div class="flex-1 mt-1 lg:mt-1 lg:h-[30rem] lg:max-h-[30rem] flex flex-col min-w-0">
								<div class="w-full h-full overflow-y-auto overflow-x-hidden scrollbar-hidden">
									{#if selectedTab === 'defaults'}
										<TitleGeneration models={catalog} bind:config={taskConfig} />
										<hr class="border-gray-100 dark:border-gray-800 my-4 w-full" />

										<ModelSelector
											title={$i18n.t('Default Selected Models')}
											tooltip={$i18n.t(
												'Models selected for new users and when preferences are reset.'
											)}
											models={$models}
											bind:modelIds={defaultModelIds}
										/>

										<hr class=" border-gray-50 dark:border-gray-800/10 my-2.5 w-full" />

										<ModelSelector
											title={$i18n.t('Default Pinned Models')}
											tooltip={$i18n.t(
												'Models pinned for new users and when preferences are reset.'
											)}
											models={$models}
											bind:modelIds={defaultPinnedModelIds}
										/>

										<hr class=" border-gray-50 dark:border-gray-800/10 my-2.5 w-full" />

										<div>
											<button
												class="flex w-full justify-between items-center"
												type="button"
												on:click={() => {
													showDefaultCapabilities = !showDefaultCapabilities;
												}}
											>
												<div class="text-xs text-gray-500 font-medium">
													{$i18n.t('Model Capabilities')}
												</div>
												<div>
													{#if showDefaultCapabilities}
														<ChevronUp className="size-3" />
													{:else}
														<ChevronDown className="size-3" />
													{/if}
												</div>
											</button>

											{#if showDefaultCapabilities}
												<div class="mt-2">
													<Capabilities bind:capabilities={defaultCapabilities} />
												</div>
											{/if}
										</div>

										<hr class=" border-gray-50 dark:border-gray-800/10 my-2.5 w-full" />

										<div>
											<button
												class="flex w-full justify-between items-center"
												type="button"
												on:click={() => {
													showDefaultParams = !showDefaultParams;
												}}
											>
												<div class="text-xs text-gray-500 font-medium">
													{$i18n.t('Model Parameters')}
												</div>
												<div>
													{#if showDefaultParams}
														<ChevronUp className="size-3" />
													{:else}
														<ChevronDown className="size-3" />
													{/if}
												</div>
											</button>

											{#if showDefaultParams}
												<div class="mt-2">
													<AdvancedParams admin={true} custom={true} bind:params={defaultParams} />
												</div>
											{/if}
										</div>
									{:else if selectedTab === 'display'}
										<ModelGroups
											{catalog}
											bind:groups={modelGroups}
											bind:renames={groupRenames}
											bind:modelIds
											bind:uploading={uploadingIcon}
										/>
									{/if}
								</div>

								<div class="flex justify-between items-center pt-3 text-sm font-medium gap-1.5">
									<div>
										<Tooltip
											content={$i18n.t('This will delete all models including custom models')}
										>
											<button
												class="text-sm font-normal text-gray-500 hover:text-gray-700 dark:text-gray-500 dark:hover:text-gray-300 transition hover:underline"
												type="button"
												on:click={() => {
													showResetModal = true;
												}}
											>
												{$i18n.t('Reset')}
											</button>
										</Tooltip>
									</div>
									<button
										class="px-3.5 py-1.5 text-sm font-medium bg-black hover:bg-gray-900 text-white dark:bg-white dark:text-black dark:hover:bg-gray-100 transition rounded-full flex items-center gap-2 whitespace-nowrap {loading
											? ' cursor-not-allowed'
											: ''}"
										type="submit"
										disabled={loading || uploadingIcon}
									>
										{$i18n.t('Save')}

										{#if loading}
											<span class="shrink-0">
												<Spinner />
											</span>
										{/if}
									</button>
								</div>
							</div>
						</div>
					</form>
				{:else}
					<div>
						<Spinner className="size-5" />
					</div>
				{/if}
			</div>
		</div>
	</div>
</Modal>
