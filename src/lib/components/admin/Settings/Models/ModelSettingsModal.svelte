<script>
	import { toast } from 'svelte-sonner';
	import { Percent } from 'lucide-svelte';

	import { getContext } from 'svelte';
	const i18n = getContext('i18n');

	import { models, config as backendConfig } from '$lib/stores';
	import { getBackendConfig, getModels, invalidateModelsCache } from '$lib/apis';
	import { deleteAllModels } from '$lib/apis/models';
	import { getModelsConfig, setModelsConfig } from '$lib/apis/configs';
	import { getTaskConfig, updateTaskConfig } from '$lib/apis/tasks';
	import { getMemoryConfig, updateMemoryConfig } from '$lib/apis/memories';

	import Modal from '$lib/components/common/Modal.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ModelGroups from './ModelGroups.svelte';
	import BillingGroups from './BillingGroups.svelte';
	import TitleGeneration from './TitleGeneration.svelte';
	import MemoryGeneration from './MemoryGeneration.svelte';
	import { collectModelGroups, retainCatalogModelIds } from '$lib/utils/model-groups';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import ModelSelector from './ModelSelector.svelte';

	import AdjustmentsHorizontal from '$lib/components/icons/AdjustmentsHorizontal.svelte';
	import Eye from '$lib/components/icons/Eye.svelte';

	export let show = false;
	export let initHandler = () => {};
	export let catalog = [];

	let config = null;
	let taskConfig = null;
	let memoryConfig = null;

	let selectedTab = 'defaults';

	let defaultModelIds = [];

	let defaultPinnedModelIds = [];

	let modelIds = [];
	let modelGroups = [];
	let groupRenames = {};

	let loading = false;
	let uploadingIcon = false;
	let showResetModal = false;
	let showBillingConfirm = false;
	let initialBilling = '';
	let billingConfig = null;
	$: selectableModels = catalog.filter(
		(model) =>
			(model.is_active ?? model.info?.is_active ?? true) &&
			!(model.meta ?? model.info?.meta)?.hidden
	);

	$: if (show) {
		init();
	}
	const init = async () => {
		[config, taskConfig, memoryConfig] = await Promise.all([
			getModelsConfig(localStorage.token),
			getTaskConfig(localStorage.token),
			getMemoryConfig(localStorage.token).catch(() => null)
		]);

		// Removed models drop out here, so saving does not persist them again.
		if (config?.DEFAULT_MODELS) {
			defaultModelIds = retainCatalogModelIds((config?.DEFAULT_MODELS).split(',').filter((id) => id), catalog)
				.slice(0, 1);
		} else {
			defaultModelIds = [];
		}

		if (config?.DEFAULT_PINNED_MODELS) {
			defaultPinnedModelIds = retainCatalogModelIds(
				(config?.DEFAULT_PINNED_MODELS).split(',').filter((id) => id),
				catalog
			);
		} else {
			defaultPinnedModelIds = [];
		}

		if (taskConfig?.TASK_MODEL && retainCatalogModelIds([taskConfig.TASK_MODEL], catalog).length === 0) {
			taskConfig.TASK_MODEL = '';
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

			billingConfig = config.MODEL_BILLING ?? { default_multiplier: '1.00', groups: {} };
			billingConfig.web_tools ??= { connection_ref: '', search: { enabled: false }, fetch: { enabled: true } };
		initialBilling = JSON.stringify(billingConfig);
		modelGroups = collectModelGroups(catalog, config.MODEL_GROUPS ?? []);
		groupRenames = {};
	};
	const submitHandler = async () => {
		loading = true;
		try {
			const res = await setModelsConfig(localStorage.token, {
				DEFAULT_MODELS: defaultModelIds.slice(0, 1).join(','),
				DEFAULT_PINNED_MODELS: defaultPinnedModelIds.join(','),
				MODEL_ORDER_LIST: modelIds,
				MODEL_GROUPS: modelGroups,
				MODEL_BILLING: billingConfig,
				EXPECTED_MODEL_BILLING: JSON.parse(initialBilling),
				MODEL_GROUP_RENAMES: groupRenames,
				DEFAULT_MODEL_METADATA: config.DEFAULT_MODEL_METADATA,
				DEFAULT_MODEL_PARAMS: config.DEFAULT_MODEL_PARAMS
			});

			if (res) {
				await updateTaskConfig(localStorage.token, taskConfig);
				if (memoryConfig) memoryConfig = await updateMemoryConfig(localStorage.token, memoryConfig);
				invalidateModelsCache();
				await Promise.all([
					getModels(localStorage.token).then((value) => models.set(value)),
					getBackendConfig().then((value) => backendConfig.set(value))
				]);
				toast.success($i18n.t('Models configuration saved successfully'));
				await initHandler();
				show = false;
			} else {
				toast.error($i18n.t('Failed to save models configuration'));
			}
		} catch (error) {
			toast.error(
				typeof error === 'string' ? $i18n.t(error) : $i18n.t('Failed to save models configuration')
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

<ConfirmDialog
    title={$i18n.t('Save multipliers?')}
    message={$i18n.t('Changes apply to newly settled requests. Previously settled bills remain unchanged.')}
    bind:show={showBillingConfirm}
    onConfirm={submitHandler}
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
							if (JSON.stringify(billingConfig) !== initialBilling) showBillingConfirm = true;
							else submitHandler();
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
								<button type="button"
									class="px-0.5 py-1 max-w-fit w-fit rounded-lg flex-1 lg:flex-none flex text-left transition {selectedTab === 'billing' ? '' : 'text-gray-500 dark:text-gray-400 hover:text-gray-900 dark:hover:text-white'}"
									on:click={() => (selectedTab = 'billing')}>
									<div class="self-center mr-2"><Percent size={16} strokeWidth={1.5} aria-hidden="true" /></div>
									<div class="self-center whitespace-nowrap">{$i18n.t('Multipliers')}</div>
								</button>
							</div>

							<div class="flex-1 mt-1 lg:mt-1 lg:h-[30rem] lg:max-h-[30rem] flex flex-col min-w-0">
								<div class="w-full h-full max-h-[60dvh] lg:max-h-none overflow-y-auto overflow-x-hidden scrollbar-hidden">
									{#if selectedTab === 'defaults'}
										<div
											class="divide-y divide-gray-100 pr-1 dark:divide-gray-800"
										>
											<TitleGeneration models={catalog} bind:config={taskConfig} />
											{#if memoryConfig}
												<MemoryGeneration models={catalog} bind:config={memoryConfig} />
											{/if}

											<ModelSelector
												title={$i18n.t('Default Pinned Models for New Users')}
												tooltip={$i18n.t(
													'Initial pinned models for new users, limited to models they can access.'
												)}
												models={selectableModels}
												bind:modelIds={defaultPinnedModelIds}
												multiple={true}
											/>

											<ModelSelector
												title={$i18n.t('Default Selected Models for New Users')}
												tooltip={$i18n.t(
													'Initial model choices for new users, limited to models they can access.'
												)}
												models={selectableModels}
												bind:modelIds={defaultModelIds}
												multiple={false}
											/>
										</div>
									{:else if selectedTab === 'billing'}
											<BillingGroups groups={modelGroups} renames={groupRenames} bind:config={billingConfig} />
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
										{#if selectedTab !== 'billing'}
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
										{/if}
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
