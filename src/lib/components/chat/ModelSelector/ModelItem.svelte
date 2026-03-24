<script lang="ts">
	import { getContext } from 'svelte';
	import dayjs from '$lib/dayjs';

	import { user } from '$lib/stores';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import { fetchContextLimits, getContextLimits } from '$lib/stores/contextLimits';

	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import { copyToClipboard } from '$lib/utils';
	import ArrowUpTray from '$lib/components/icons/ArrowUpTray.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import ModelItemMenu from './ModelItemMenu.svelte';
	import EllipsisHorizontal from '$lib/components/icons/EllipsisHorizontal.svelte';
	import { toast } from 'svelte-sonner';
	import ChatBubbleOval from '$lib/components/icons/ChatBubbleOval.svelte';
	import Photo from '$lib/components/icons/Photo.svelte';
	import Document from '$lib/components/icons/Document.svelte';
	import Palette from '$lib/components/icons/Palette.svelte';

	const i18n = getContext('i18n');

	export let selectedModelIdx: number = -1;
	export let item: any = {};
	export let index: number = -1;
	export let value: string = '';

	export let unloadModelHandler: (modelValue: string) => void = () => {};
	export let pinModelHandler: (modelId: string) => void = () => {};

	export let onClick: () => void = () => {};

	const copyLinkHandler = async (model) => {
		const baseUrl = window.location.origin;
		const res = await copyToClipboard(`${baseUrl}/?model=${encodeURIComponent(model.id)}`);

		if (res) {
			toast.success($i18n.t('Copied link to clipboard'));
		} else {
			toast.error($i18n.t('Failed to copy link'));
		}
	};

	let showMenu = false;
	let contextMax = 0;

	const getModelCapabilities = (model: any) => model?.info?.meta?.capabilities ?? {};

	const getLocaleNumber = (value: number, lang: string, maxFractionDigits: number) =>
		new Intl.NumberFormat(lang || 'en-US', {
			maximumFractionDigits: maxFractionDigits,
			useGrouping: false
		}).format(value);

	const toNumber = (value: unknown): number | null => {
		const number = Number(value);
		return Number.isFinite(number) ? number : null;
	};

	const formatContextTooltip = (maxTokens: number, lang: string) => {
		if (!Number.isFinite(maxTokens) || maxTokens <= 0) {
			return '';
		}

		return $i18n.t('{{count}}K context', {
			count: getLocaleNumber(maxTokens / 1_000, lang, 0)
		});
	};

	const formatPriceTooltip = (price: Record<string, unknown> | null, lang: string) => {
		if (!price) {
			return '';
		}

		const requestPrice = toNumber(price.request_price);
		if (requestPrice !== null && requestPrice > 0) {
			return $i18n.t('{{price}} / request', {
				price: getLocaleNumber(requestPrice, lang, 6)
			});
		}

		const promptPrice = toNumber(price.prompt_price);
		const completionPrice = toNumber(price.completion_price);

		if (promptPrice === null && completionPrice === null) {
			return '';
		}

		return $i18n.t('Input: {{input}}/M | Output: {{output}}/M', {
			input: getLocaleNumber(promptPrice ?? 0, lang, 6),
			output: getLocaleNumber(completionPrice ?? 0, lang, 6)
		});
	};

	const loadContextLimit = async () => {
		const modelId = item?.model?.id ?? item?.value ?? '';
		if (!modelId) {
			return;
		}

		const limits = await fetchContextLimits(localStorage.token ?? '', modelId);
		if ((item?.model?.id ?? item?.value ?? '') === modelId) {
			contextMax = limits.max;
		}
	};

	const getModelModalities = (model: any): string[] => {
		const rawModalities =
			model?.info?.meta?.modalities ?? model?.info?.modalities ?? model?.modalities;

		if (Array.isArray(rawModalities)) {
			return rawModalities.map((modality) => String(modality).toLowerCase());
		}

		if (typeof rawModalities === 'string') {
			return rawModalities
				.split(',')
				.map((modality) => modality.trim().toLowerCase())
				.filter(Boolean);
		}

		return [];
	};

	const supportsCapability = (model: any, capability: 'text' | 'vision' | 'file') => {
		const capabilities = getModelCapabilities(model);
		const modalities = getModelModalities(model);

		if (capability === 'text' && typeof capabilities?.text === 'boolean') {
			return capabilities.text;
		}

		if (capability === 'vision' && typeof capabilities?.vision === 'boolean') {
			return capabilities.vision;
		}

		if (capability === 'file') {
			if (typeof capabilities?.file_upload === 'boolean') {
				return capabilities.file_upload;
			}
		}

		if (modalities.length > 0) {
			const modalityMap = {
				text: ['text', 'chat', 'language'],
				vision: ['vision', 'image', 'images', 'image_input', 'image-input', 'visual', 'multimodal'],
				file: ['file', 'files', 'document', 'documents']
			};

			return modalities.some((modality) => modalityMap[capability].includes(modality));
		}

		return capability === 'text';
	};

	const getCapabilityClass = (enabled: boolean) =>
		enabled ? 'text-gray-700 dark:text-gray-200' : 'text-gray-300 dark:text-gray-600';

	const getCapabilityTooltip = (enabled: boolean, enabledKey: string, disabledKey: string) =>
		$i18n.t(enabled ? enabledKey : disabledKey);

	$: supportsText = supportsCapability(item.model, 'text');
	$: supportsVision = supportsCapability(item.model, 'vision');
	$: supportsFile = supportsCapability(item.model, 'file');
	$: supportsImageGen = getModelCapabilities(item.model)?.is_image_model === true;
	$: textCapabilityTooltip = getCapabilityTooltip(
		supportsText,
		'Supports text conversation',
		'Does not support text conversation'
	);
	$: visionCapabilityTooltip = getCapabilityTooltip(
		supportsVision,
		'Supports image input',
		'Does not support image input'
	);
	$: fileCapabilityTooltip = getCapabilityTooltip(
		supportsFile,
		'Supports file input',
		'Does not support file input'
	);
	$: imageGenerationCapabilityTooltip = getCapabilityTooltip(
		supportsImageGen,
		'Supports image generation',
		'Does not support image generation'
	);
	$: lang = $i18n.language ?? 'en-US';
	$: price = item?.model?.info?.price ?? item?.model?.price ?? null;
	$: contextMax = getContextLimits(item?.model?.id ?? item?.value ?? '').max;
	$: contextTooltip = formatContextTooltip(contextMax, lang);
	$: priceTooltip = formatPriceTooltip(price, lang);
</script>

<button
	role="option"
	aria-selected={value === item.value}
	aria-label={$i18n.t('Select {{modelName}} model', { modelName: item.label })}
	class="flex group/item w-full text-left font-medium line-clamp-1 select-none items-center rounded-button py-2 pl-3 pr-1.5 text-sm text-gray-700 dark:text-gray-100 outline-hidden transition-all duration-75 hover:bg-gray-100 dark:hover:bg-gray-800 rounded-xl cursor-pointer data-highlighted:bg-muted {index ===
	selectedModelIdx
		? 'bg-gray-100 dark:bg-gray-800 group-hover:bg-transparent'
		: ''}"
	style="content-visibility:auto;contain-intrinsic-size:auto 42px"
	data-arrow-selected={index === selectedModelIdx}
	data-value={item.value}
	on:click={() => {
		onClick();
	}}
>
	<div class="flex flex-col flex-1 gap-1.5">
		<!-- {#if (item?.model?.tags ?? []).length > 0}
			<div
				class="flex gap-0.5 self-center items-start h-full w-full translate-y-[0.5px] overflow-x-auto scrollbar-none"
			>
				{#each item.model?.tags.sort((a, b) => a.name.localeCompare(b.name)) as tag}
					<Tooltip content={tag.name} className="flex-shrink-0">
						<div
							class=" text-xs font-semibold px-1 rounded-sm uppercase bg-gray-500/20 text-gray-700 dark:text-gray-200"
						>
							{tag.name}
						</div>
					</Tooltip>
				{/each}
			</div>
		{/if} -->

		<div class="flex items-center gap-2">
			<div class="flex items-center min-w-fit">
				<Tooltip content={contextTooltip} placement="top-start">
					<img
						src={`${WEBUI_API_BASE_URL}/models/model/profile/image?id=${item.model.id}&lang=${$i18n.language}`}
						alt={$i18n.t('{{modelName}} profile image', { modelName: item.label })}
						class="rounded-full size-5 flex items-center"
						loading={index < 8 ? 'eager' : 'lazy'}
						on:mouseenter={loadContextLimit}
					/>
				</Tooltip>
			</div>

			<div class="flex items-center">
				<Tooltip content={priceTooltip} placement="top-start">
					<div class="line-clamp-1">
						{item.label}
					</div>
				</Tooltip>
			</div>

			<div class=" shrink-0 flex items-center gap-2">
				{#if item.model.owned_by === 'ollama'}
					{#if (item.model.ollama?.details?.parameter_size ?? '') !== ''}
						<div class="flex items-center translate-y-[0.5px]">
							<Tooltip
								content={`${
									item.model.ollama?.details?.quantization_level
										? item.model.ollama?.details?.quantization_level + ' '
										: ''
								}${
									item.model.ollama?.size
										? `(${(item.model.ollama?.size / 1024 ** 3).toFixed(1)}GB)`
										: ''
								}`}
								className="self-end"
							>
								<span class=" text-xs font-medium text-gray-600 dark:text-gray-400 line-clamp-1"
									>{item.model.ollama?.details?.parameter_size ?? ''}</span
								>
							</Tooltip>
						</div>
					{/if}
					{#if item.model.ollama?.expires_at && new Date(item.model.ollama?.expires_at * 1000) > new Date()}
						<div class="flex items-center translate-y-[0.5px] px-0.5">
							<Tooltip
								content={`${$i18n.t('Unloads {{FROM_NOW}}', {
									FROM_NOW: dayjs(item.model.ollama?.expires_at * 1000).fromNow()
								})}`}
								className="self-end"
							>
								<div class=" flex items-center">
									<span class="relative flex size-2">
										<span
											class="animate-ping absolute inline-flex h-full w-full rounded-full bg-green-400 opacity-75"
										></span>
										<span class="relative inline-flex rounded-full size-2 bg-green-500"></span>
									</span>
								</div>
							</Tooltip>
						</div>
					{/if}
				{/if}

				<!-- {JSON.stringify(item.info)} -->

				<div class="shrink-0 flex items-center gap-1.5">
					<Tooltip content={textCapabilityTooltip}>
						<div class={`translate-y-[1px] ${getCapabilityClass(supportsText)}`}>
							<ChatBubbleOval className="size-3.5" strokeWidth={supportsText ? '1.75' : '1.5'} />
						</div>
					</Tooltip>

					<Tooltip content={visionCapabilityTooltip}>
						<div class={`translate-y-[1px] ${getCapabilityClass(supportsVision)}`}>
							<Photo className="size-3.5" strokeWidth={supportsVision ? '1.75' : '1.5'} />
						</div>
					</Tooltip>

					<Tooltip content={fileCapabilityTooltip}>
						<div class={`translate-y-[1px] ${getCapabilityClass(supportsFile)}`}>
							<Document className="size-3.5" strokeWidth={supportsFile ? '1.75' : '1.5'} />
						</div>
					</Tooltip>

					<Tooltip content={imageGenerationCapabilityTooltip}>
						<div class={`translate-y-[1px] ${getCapabilityClass(supportsImageGen)}`}>
							<Palette className="size-3.5" strokeWidth={supportsImageGen ? '1.75' : '1.5'} />
						</div>
					</Tooltip>
				</div>

				{#if item.model?.direct}
					<Tooltip content={`${$i18n.t('Direct')}`}>
						<div class="translate-y-[1px]">
							<svg
								xmlns="http://www.w3.org/2000/svg"
								viewBox="0 0 16 16"
								fill="currentColor"
								class="size-3 text-gray-500 dark:text-gray-400"
							>
								<path
									fill-rule="evenodd"
									d="M2 2.75A.75.75 0 0 1 2.75 2C8.963 2 14 7.037 14 13.25a.75.75 0 0 1-1.5 0c0-5.385-4.365-9.75-9.75-9.75A.75.75 0 0 1 2 2.75Zm0 4.5a.75.75 0 0 1 .75-.75 6.75 6.75 0 0 1 6.75 6.75.75.75 0 0 1-1.5 0C8 10.35 5.65 8 2.75 8A.75.75 0 0 1 2 7.25ZM3.5 11a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3Z"
									clip-rule="evenodd"
								/>
							</svg>
						</div>
					</Tooltip>
				{/if}
			</div>
		</div>
	</div>

	<div class="ml-auto pl-2 pr-1 flex items-center gap-1.5 shrink-0">
		{#if $user?.role === 'admin' && item.model.owned_by === 'ollama' && item.model.ollama?.expires_at && new Date(item.model.ollama?.expires_at * 1000) > new Date()}
			<Tooltip
				content={`${$i18n.t('Eject')}`}
				className="flex-shrink-0 group-hover/item:opacity-100 opacity-0 "
			>
				<button
					class="flex"
					aria-label={$i18n.t('Eject model')}
					on:click={(e) => {
						e.preventDefault();
						e.stopPropagation();
						unloadModelHandler(item.value);
					}}
				>
					<ArrowUpTray className="size-3" />
				</button>
			</Tooltip>
		{/if}

		<ModelItemMenu
			bind:show={showMenu}
			model={item.model}
			{pinModelHandler}
			copyLinkHandler={() => {
				copyLinkHandler(item.model);
			}}
		>
			<button
				aria-label={`${$i18n.t('More Options')}`}
				class="flex"
				on:click={(e) => {
					e.preventDefault();
					e.stopPropagation();
					showMenu = !showMenu;
				}}
			>
				<EllipsisHorizontal />
			</button>
		</ModelItemMenu>

		{#if value === item.value}
			<div>
				<Check className="size-3" />
			</div>
		{/if}
	</div>
</button>
