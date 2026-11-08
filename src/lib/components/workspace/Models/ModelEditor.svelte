<script lang="ts">
	import { toast } from 'svelte-sonner';

	import { onMount, getContext, tick } from 'svelte';
	import { models, user, type Model } from '$lib/stores';
	import { DEFAULT_CAPABILITIES, LEGACY_REASONING_FIELDS } from '$lib/constants';

	import AdvancedParams from '$lib/components/chat/Settings/Advanced/AdvancedParams.svelte';
	import Tags from '$lib/components/common/Tags.svelte';
	import Capabilities from '$lib/components/workspace/Models/Capabilities.svelte';
	import LongTextEditor from '$lib/components/common/LongTextEditor.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import AccessControlModal from '../common/AccessControlModal.svelte';
	import LockClosed from '$lib/components/icons/LockClosed.svelte';
	import { updateModelAccessGrants } from '$lib/apis/models';
	import {
		modelGroupName,
		normalizeModelGroup,
		type ModelGroupConfig
	} from '$lib/utils/model-groups';

	const i18n = getContext('i18n');

	export let onSubmit: Function;
	export let onBack: null | Function = null;

	// Directory rows carry these server fields beyond the shared store type.
	type DirectoryModel = Model & { preset?: boolean; direct?: boolean };
	$: directoryModels = $models as DirectoryModel[];

	export let model = null;
	export let edit = false;
	export let persisted = edit;

	export let preset = true;
	export let modelGroups: ModelGroupConfig[] = [];
	let groupName = 'Default';
	let limits: {
		max_context_tokens?: number;
		compaction_threshold_tokens?: number;
		max_output_tokens?: number;
	} = {};

	let loading = false;

	let showAdvanced = false;
	let showAccessControlModal = false;

	let loaded = false;

	let id = '';
	let name = '';

	$: if (!edit) {
		if (name) {
			id = name
				.replace(/\s+/g, '-')
				.replace(/[^a-zA-Z0-9-]/g, '')
				.toLowerCase();
		}
	}

	let info: any = {
		id: '',
		base_model_id: null,
		name: '',
		meta: {
			description: '',
			tags: []
		},
		params: {}
	};

	let params: any = {};

	let capabilities: typeof DEFAULT_CAPABILITIES & {
		output_text?: boolean;
		image_quality_selection?: boolean;
		image_aspect_ratio_selection?: boolean;
		image_resolutions?: string[];
	} = { ...DEFAULT_CAPABILITIES };
	let accessGrants = [];
	const submitHandler = async () => {
		loading = true;
		if (!capabilities.text && !capabilities.vision) {
			toast.error($i18n.t('Select at least one input modality'));
			loading = false;
			return;
		}
		if (capabilities.output_text === false && !capabilities.is_image_model) {
			toast.error($i18n.t('Select at least one output modality'));
			loading = false;
			return;
		}
		if (capabilities.is_image_model && capabilities.image_quality_selection && capabilities.image_resolutions?.length === 0) {
			toast.error($i18n.t('Select at least one image quality'));
			loading = false;
			return;
		}
		if (!preset) {
			if (
				limits.compaction_threshold_tokens &&
				limits.max_context_tokens &&
				limits.compaction_threshold_tokens >= limits.max_context_tokens
			) {
				toast.error($i18n.t('Compaction threshold must be smaller than context length'));
				loading = false;
				return;
			}
		}

		info.id = id;
		info.name = name;

		if (id === '') {
			toast.error($i18n.t('Model ID is required.'));
			loading = false;

			return;
		}

		if (name === '') {
			toast.error($i18n.t('Model Name is required.'));
			loading = false;

			return;
		}

		info.params = { ...info.params, ...params };
		delete info.params.function_calling;
		for (const key of LEGACY_REASONING_FIELDS) {
			delete info[key];
			delete info.meta[key];
			delete info.params[key];
		}

		// Catalog rows keep access changes in the form until their first save.
		info.access_grants = persisted ? null : accessGrants;
		info.meta.capabilities = capabilities;
		if (!preset) {
			info.meta.tags = [
				{ name: normalizeModelGroup(groupName) },
				...(info.meta.tags ?? []).slice(1)
			];
			for (const key of [
				'max_context_tokens',
				'compaction_threshold_tokens',
				'max_output_tokens'
			] as const) {
				if (limits[key]) info.meta[key] = limits[key];
				else delete info.meta[key];
			}
			delete info.meta.recommended_context_tokens;
			delete info.meta.recommended_output_tokens;
			delete info.params.max_tokens;
		}

		info.meta.description = info.meta.description?.trim() || null;

		for (const key of [
			'suggestion_prompts',
			'toolIds',
			'skillIds',
			'filterIds',
			'defaultFilterIds',
			'actionIds',
			'defaultFeatureIds',
			'builtinTools'
		]) {
			delete info.meta[key];
		}
		delete info.params.system;
		info.params.stop = params.stop
			? (typeof params.stop === 'string' ? params.stop.split(',') : params.stop).filter((s) =>
					s.trim()
				)
			: null;
		Object.keys(info.params).forEach((key) => {
			if (info.params[key] === '' || info.params[key] === null) {
				delete info.params[key];
			}
		});

		await onSubmit(info);

		loading = false;
	};

	onMount(async () => {
		const workspaceContainer = document.getElementById('workspace-container');
		if (workspaceContainer) {
			workspaceContainer.scrollTop = 0;
		}

		if (model) {
			groupName = modelGroupName(model);
			const contextLimit = model.meta?.max_context_tokens ?? model.contextWindow ?? 256_000;
			const compactLimit = model.meta?.compaction_threshold_tokens ?? model.meta?.recommended_context_tokens;
			limits = {
				max_context_tokens: contextLimit,
				compaction_threshold_tokens:
					compactLimit > 0 && compactLimit < contextLimit
						? compactLimit : Math.min(220_000, Math.floor(contextLimit * 220 / 256)),
				max_output_tokens: model.meta?.max_output_tokens ?? model.maxTokens
			};
			name = model.name;
			await tick();

			id = model.id;

			if (model.base_model_id) {
				const base_model = directoryModels
					.filter((m) => !m?.preset || (edit && m.id === model.base_model_id))
					.find((m) => [model.base_model_id, `${model.base_model_id}:latest`].includes(m.id));

				if (base_model) {
					model.base_model_id = base_model.id;
				} else if (!edit) {
					model.base_model_id = null;
				}
			}

			params = { ...params, ...model?.params };
			delete params.system;
			delete params.function_calling;
			for (const key of LEGACY_REASONING_FIELDS) delete params[key];
			params.stop = params?.stop
				? (typeof params.stop === 'string' ? params.stop.split(',') : (params?.stop ?? [])).join(
						','
					)
				: null;

			const nativeImage = /^(?:gpt-image-|nano-banana-|grok-(?:imagine-image|image)(?:$|-)|gemini-.*image)/i.test(
				String(model.meta?.catalogModelId ?? model.id).split('/').at(-1) ?? ''
			);
			capabilities = {
				...capabilities,
				...(model?.meta?.capabilities ?? {}),
				...(!edit && nativeImage ? { text: true, vision: true, is_image_model: true, output_text: false } : {})
			};

			accessGrants = model?.access_grants ?? [];

			info = {
				...info,
				...JSON.parse(
					JSON.stringify(
						model
							? model
							: {
									id: model.id,
									name: model.name
								}
					)
				)
			};
		}

		loaded = true;
	});
</script>

{#if loaded}
	<AccessControlModal
		bind:show={showAccessControlModal}
		bind:accessGrants
		accessRoles={preset ? ['read', 'write'] : ['read']}
		share={$user?.permissions?.sharing?.models || $user?.role === 'admin'}
		sharePublic={$user?.permissions?.sharing?.public_models || $user?.role === 'admin'}
		shareUsers={($user?.permissions?.access_grants?.allow_users ?? true) || $user?.role === 'admin'}
		onChange={async () => {
			if (persisted && model?.id) {
				try {
					await updateModelAccessGrants(
						localStorage.token,
						model.id,
						model.name ?? name,
						accessGrants
					);
					toast.success($i18n.t('Saved'));
				} catch (error) {
					toast.error(error?.detail ?? `${error}`);
				}
			}
		}}
	/>

	{#if onBack}
		<button
			class="flex space-x-1"
			on:click={() => {
				onBack();
			}}
		>
			<div class=" self-center">
				<svg
					xmlns="http://www.w3.org/2000/svg"
					viewBox="0 0 20 20"
					fill="currentColor"
					class="h-4 w-4"
				>
					<path
						fill-rule="evenodd"
						d="M17 10a.75.75 0 01-.75.75H5.612l4.158 3.96a.75.75 0 11-1.04 1.08l-5.5-5.25a.75.75 0 010-1.08l5.5-5.25a.75.75 0 111.04 1.08L5.612 9.25H16.25A.75.75 0 0117 10z"
						clip-rule="evenodd"
					/>
				</svg>
			</div>
			<div class=" self-center text-sm font-medium">{$i18n.t('Back')}</div>
		</button>
	{/if}

	<div class="w-full max-h-full flex justify-center">
		{#if !edit || (edit && model)}
			<form
				class="flex flex-col md:flex-row w-full gap-3 md:gap-6"
				on:submit|preventDefault={() => {
					submitHandler();
				}}
			>
				<div class="w-full px-1">
					<div class="flex flex-row gap-4 md:gap-6 w-full">
						<div class="flex flex-col w-full flex-1">
							<div class="flex justify-between items-start my-2">
								<div class=" flex flex-col w-full">
									<div class="flex-1 w-full">
										<input
											class="text-xl w-full bg-transparent outline-hidden"
											placeholder={$i18n.t('Model Name')}
											bind:value={name}
											required
										/>
									</div>

									<div class="flex-1 w-full">
										<div>
											<input
												class="text-xs w-full bg-transparent outline-hidden"
												placeholder={$i18n.t('Model ID')}
												bind:value={id}
												disabled={edit}
												required
											/>
										</div>
									</div>
								</div>

								<div class="shrink-0">
									<button
										class="bg-gray-50 shrink-0 hover:bg-gray-100 text-black dark:bg-gray-850 dark:hover:bg-gray-800 dark:text-white transition px-2 py-1 rounded-full flex gap-1 items-center"
										type="button"
										on:click={() => {
											showAccessControlModal = true;
										}}
									>
										<LockClosed strokeWidth="2.5" className="size-3.5 shrink-0" />

										<div class="text-sm font-medium shrink-0">
											{$i18n.t('Access')}
										</div>
									</button>
								</div>
							</div>

							{#if preset}
								<div class="mb-1">
									<div class=" text-xs font-medium mb-1 text-gray-500">
										{$i18n.t('Base Model (From)')}
									</div>

									<div>
										<select
											class="text-sm w-full bg-transparent outline-hidden"
											placeholder={$i18n.t('Select a base model (e.g. llama3, deepseek-v4)')}
											bind:value={info.base_model_id}
											required
										>
											<option value={null} class=" text-gray-900"
												>{$i18n.t('Select a base model')}</option
											>
											{#each directoryModels.filter((m) => (model ? m.id !== model.id || (edit && m.id === info.base_model_id) : true) && (!m?.preset || (edit && m.id === info.base_model_id)) && !(m?.direct ?? false) && (!(m?.info?.meta?.hidden ?? false) || m.id === info.base_model_id)) as model}
												<option value={model.id} class=" text-gray-900">{model.name}</option>
											{/each}
										</select>
									</div>
								</div>
							{/if}

							{#if !preset}
								<div class="my-4 space-y-4">
									{#each [['max_context_tokens', 'Maximum context length'], ['compaction_threshold_tokens', 'Auto-compaction threshold'], ['max_output_tokens', 'Maximum output length']] as [key, label]}
										<label class="flex min-w-0 flex-col gap-1 text-sm">
											<span class="text-xs font-medium text-gray-500">{$i18n.t(label)}</span>
											<input
												class="w-full min-w-0 bg-transparent py-1 text-sm text-gray-900 outline-hidden tabular-nums dark:text-gray-100"
												type="number"
												min="1"
												step="1"
												bind:value={limits[key]}
												placeholder={$i18n.t('Automatic')}
											/>
										</label>
									{/each}
								</div>
							{/if}

							<div class="w-full mb-3 max-w-full">
								{#if !preset}
									<label class="flex min-w-0 flex-col gap-1">
										<span class="text-xs font-medium text-gray-500">{$i18n.t('Model group')}</span>
										<input
											class="w-full min-w-0 bg-transparent py-1 text-sm outline-hidden"
											list="model-display-groups"
											maxlength="128"
											value={groupName}
											on:input={(event) => {
												groupName = event.currentTarget.value;
											}}
											placeholder={$i18n.t('Default')}
										/>
									</label>
									<datalist id="model-display-groups">
										{#each modelGroups as group (group.name)}
											<option value={group.name}></option>
										{/each}
									</datalist>
								{:else}
									<div class="">
										<Tags
											tags={info?.meta?.tags ?? []}
											on:delete={(e) => {
												const tagName = e.detail;
												info.meta.tags = info.meta.tags.filter((tag) => tag.name !== tagName);
											}}
											on:add={(e) => {
												const tagName = e.detail;
												if (!(info?.meta?.tags ?? null)) {
													info.meta.tags = [{ name: tagName }];
												} else {
													info.meta.tags = [...info.meta.tags, { name: tagName }];
												}
											}}
										/>
									</div>
								{/if}
							</div>

							<div class="mb-3">
								<div class="mb-1 text-xs font-medium text-gray-500">
									{$i18n.t('Description')}
								</div>
								<LongTextEditor
									className="text-sm w-full bg-transparent py-1 outline-hidden resize-none overflow-y-hidden"
									placeholder={$i18n.t('Add a short description about what this model does')}
									showHistoryControls={false}
									bind:value={info.meta.description}
								/>
							</div>
						</div>
					</div>

					<div class="my-4">
						<Capabilities bind:capabilities />
					</div>

					<div class="my-2">
						<div class="flex w-full justify-between">
							<div class=" self-center text-xs font-medium text-gray-500">
								{$i18n.t('Model Params')}
							</div>
						</div>

						<div class="mt-2">
							<div class="flex w-full justify-between">
								<div class=" self-center text-xs font-medium">
									{$i18n.t('Advanced Params')}
								</div>

								<button
									class="p-1 px-3 text-xs flex rounded-sm transition"
									type="button"
									on:click={() => {
										showAdvanced = !showAdvanced;
									}}
								>
									{#if showAdvanced}
										<span class="ml-2 self-center">{$i18n.t('Hide')}</span>
									{:else}
										<span class="ml-2 self-center">{$i18n.t('Show')}</span>
									{/if}
								</button>
							</div>

							{#if showAdvanced}
								<div class="my-2">
									<AdvancedParams admin={true} custom={true} showMaxTokens={preset} bind:params />
								</div>
							{/if}
						</div>
					</div>

					<hr class=" border-gray-100/30 dark:border-gray-850/30 my-4" />

					<div class="my-2 flex justify-end">
						<button
							class=" text-sm px-3 py-2 transition rounded-lg {loading
								? ' cursor-not-allowed bg-black hover:bg-gray-900 text-white dark:bg-white dark:hover:bg-gray-100 dark:text-black'
								: 'bg-black hover:bg-gray-900 text-white dark:bg-white dark:hover:bg-gray-100 dark:text-black'} flex w-full justify-center"
							type="submit"
							disabled={loading}
						>
							<div class=" self-center font-medium">
								{#if edit}
									{$i18n.t('Save & Update')}
								{:else}
									{$i18n.t('Save & Create')}
								{/if}
							</div>

							{#if loading}
								<div class="ml-1.5 self-center">
									<Spinner />
								</div>
							{/if}
						</button>
					</div>
				</div>
			</form>
		{/if}
	</div>
{/if}
