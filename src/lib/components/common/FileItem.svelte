<script lang="ts">
	import { createEventDispatcher, getContext } from 'svelte';
	import { WEBUI_API_BASE_URL } from '$lib/constants';

	import { formatFileSize } from '$lib/utils';
	import { settings } from '$lib/stores';
	import { formatTokenCount } from '$lib/utils/tokenEstimation';

	import FileItemModal from './FileItemModal.svelte';
	import Tooltip from './Tooltip.svelte';
	import ArrowDownTray from '$lib/components/icons/ArrowDownTray.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();

	export let className = 'w-60';
	export let colorClassName =
		'bg-white dark:bg-gray-850 border border-gray-50/30 dark:border-gray-800/30';
	export let url: string | null = null;
	export let downloadUrl: string | null = null;

	export let dismissible = false;
	export let modal = false;
	export let loading = false;

	export let item = null;
	export let edit = false;
	export let small = false;

	export let name: string;
	export let type: string;
	export let size: number;
	export let estimatedTokens: number = 0;
	export let progress: any = null;

	import FileTypeIcon from './FileTypeIcon.svelte';
	import Database from '../icons/Database.svelte';
	import ChatBubble from '../icons/ChatBubble.svelte';
	import Folder from '../icons/Folder.svelte';
	let showModal = false;

	const decodeString = (str: string) => {
		try {
			return decodeURIComponent(str);
		} catch (e) {
			return str;
		}
	};

	const clamp = (value: number, min = 0, max = 100) => Math.min(max, Math.max(min, value));
	const progressRadius = 8;
	const progressCircumference = 2 * Math.PI * progressRadius;

	$: progressPhase = progress?.phase ?? (loading ? 'uploading' : 'completed');
	$: uploadPercent = clamp(Number(progress?.uploadPercent ?? 0));
	$: processPercent = clamp(Number(progress?.processPercent ?? progress?.progress ?? 0));
	$: progressPercent = (() => {
		if (!loading || progressPhase === 'completed') {
			return 100;
		}
		if (progressPhase === 'uploading') {
			return clamp(uploadPercent * 0.25);
		}
		if (progressPhase === 'waiting' || progressPhase === 'preparing') {
			return 25;
		}
		return clamp(25 + processPercent * 0.7, 25, 95);
	})();
	$: progressStrokeOffset =
		progressCircumference - (clamp(progressPercent) / 100) * progressCircumference;
	$: progressLabel = (() => {
		if (progressPhase === 'uploading') {
			return `已上传 ${formatFileSize(Number(progress?.uploadLoaded ?? 0))} / ${formatFileSize(
				Number(progress?.uploadTotal ?? size ?? 0)
			)}`;
		}
		if (progressPhase === 'waiting' || progressPhase === 'preparing') {
			const queuedAhead = Number(progress?.queuedAhead ?? 0);
			return queuedAhead > 0 ? `等待中 · 前面 ${queuedAhead} 个任务` : '等待中';
		}
		if (progressPhase === 'failed') {
			return '处理失败';
		}

		const totalPages = Number(progress?.totalPages ?? 0);
		const completedPages = Number(progress?.completedPages ?? 0);
		if (totalPages > 0) {
			return `已处理 ${Math.round(processPercent)}% · ${completedPages}/${totalPages} 页`;
		}
		return `已处理 ${Math.round(processPercent)}%`;
	})();
</script>

{#if item}
	<FileItemModal bind:show={showModal} bind:item {edit} />
{/if}

<div class="relative group {className}" class:flex={downloadUrl !== null}>
	<button
		class="p-1.5 min-w-0 flex items-center gap-1 {downloadUrl ? 'flex-1' : 'w-full'} {colorClassName} {small
			? 'rounded-xl p-2'
			: 'rounded-2xl'} text-left"
		type="button"
		on:click={async () => {
			if (item?.file?.data?.content || item?.type === 'file' || item?.content || modal) {
				showModal = !showModal;
			} else {
				if (url) {
					if (type === 'file') {
						if (url.startsWith('http')) {
							window.open(`${url}/content`, '_blank').focus();
						} else {
							window.open(`${WEBUI_API_BASE_URL}/files/${url}/content`, '_blank').focus();
						}
					} else {
						window.open(`${url}`, '_blank').focus();
					}
				}
			}

			dispatch('click');
		}}
	>
		{#if !small}
			<div
				class="size-10 shrink-0 flex justify-center items-center bg-black/20 dark:bg-white/10 text-white rounded-xl"
			>
				{#if !loading}
					{#if type === 'file' || type === 'doc' || type === 'workspace_file'}
						<FileTypeIcon {name} className="size-7" />
					{:else}
						<svg
							xmlns="http://www.w3.org/2000/svg"
							viewBox="0 0 24 24"
							fill="currentColor"
							aria-hidden="true"
							class=" size-4.5"
						>
							<path
								fill-rule="evenodd"
								d="M5.625 1.5c-1.036 0-1.875.84-1.875 1.875v17.25c0 1.035.84 1.875 1.875 1.875h12.75c1.035 0 1.875-.84 1.875-1.875V12.75A3.75 3.75 0 0 0 16.5 9h-1.875a1.875 1.875 0 0 1-1.875-1.875V5.25A3.75 3.75 0 0 0 9 1.5H5.625ZM7.5 15a.75.75 0 0 1 .75-.75h7.5a.75.75 0 0 1 0 1.5h-7.5A.75.75 0 0 1 7.5 15Zm.75 2.25a.75.75 0 0 0 0 1.5H12a.75.75 0 0 0 0-1.5H8.25Z"
								clip-rule="evenodd"
							/>
							<path
								d="M12.971 1.816A5.23 5.23 0 0 1 14.25 5.25v1.875c0 .207.168.375.375.375H16.5a5.23 5.23 0 0 1 3.434 1.279 9.768 9.768 0 0 0-6.963-6.963Z"
							/>
						</svg>
					{/if}
				{:else}
					<Tooltip as="span" content={progressLabel} placement="top">
						<svg
							class="size-5 -rotate-90 animate-spin motion-reduce:animate-none"
							viewBox="0 0 20 20"
							aria-label={progressLabel}
						>
							<circle
								cx="10"
								cy="10"
								r={progressRadius}
								fill="none"
								stroke="currentColor"
								stroke-opacity="0.2"
								stroke-width="2.5"
							/>
							<circle
								cx="10"
								cy="10"
								r={progressRadius}
								fill="none"
								stroke="currentColor"
								stroke-width="2.5"
								stroke-linecap="round"
								stroke-dasharray={progressCircumference}
								stroke-dashoffset={progressStrokeOffset}
							/>
						</svg>
					</Tooltip>
				{/if}
			</div>
		{:else}
			<div class="pl-1.5">
				{#if !loading}
					<Tooltip
						content={type === 'collection'
							? $i18n.t('Collection')
							: type === 'chat'
								? $i18n.t('Chat')
								: type === 'file'
									? $i18n.t('File')
									: $i18n.t('Document')}
						placement="top"
					>
						{#if type === 'collection'}
							<Database />
						{:else if type === 'chat'}
							<ChatBubble />
						{:else if type === 'folder'}
							<Folder />
						{:else}
							<FileTypeIcon {name} />
						{/if}
					</Tooltip>
				{:else}
					<Tooltip as="span" content={progressLabel} placement="top">
						<svg
							class="size-5 -rotate-90 animate-spin text-gray-500 motion-reduce:animate-none dark:text-gray-300"
							viewBox="0 0 20 20"
							aria-label={progressLabel}
						>
							<circle
								cx="10"
								cy="10"
								r={progressRadius}
								fill="none"
								stroke="currentColor"
								stroke-opacity="0.2"
								stroke-width="2.5"
							/>
							<circle
								cx="10"
								cy="10"
								r={progressRadius}
								fill="none"
								stroke="currentColor"
								stroke-width="2.5"
								stroke-linecap="round"
								stroke-dasharray={progressCircumference}
								stroke-dashoffset={progressStrokeOffset}
							/>
						</svg>
					</Tooltip>
				{/if}
			</div>
		{/if}

		{#if !small}
			<div class="flex flex-col justify-center -space-y-0.5 px-2.5 w-full">
				<div class=" dark:text-gray-100 text-sm font-medium line-clamp-1 mb-1">
					{decodeString(name)}
				</div>

				<div
					class=" flex justify-between text-xs line-clamp-1 {($settings?.highContrastMode ?? false)
						? 'text-gray-800 dark:text-gray-100'
						: 'text-gray-500'}"
				>
					{#if loading}
						<span class="line-clamp-1">{$i18n.t('Processing')}</span>
					{:else if type === 'file'}
						{$i18n.t('File')}
					{:else if type === 'doc'}
						{$i18n.t('Document')}
					{:else if type === 'collection'}
						{$i18n.t('Collection')}
					{:else}
						<span class=" capitalize line-clamp-1">{type}</span>
					{/if}
					{#if !loading && size}
						<span class="capitalize">{formatFileSize(size)}</span>
					{/if}
				</div>
			</div>
		{:else}
			<Tooltip content={decodeString(name)} className="flex flex-col w-full" placement="top-start">
				<div class="flex flex-col justify-center -space-y-0.5 px-1 w-full">
					<div class=" dark:text-gray-100 text-sm flex justify-between items-center">
						<div class="font-medium line-clamp-1 flex-1 pr-1">{decodeString(name)}</div>
						<div class="flex items-center gap-1 shrink-0">
							{#if estimatedTokens > 0}
								<div class="text-gray-400 text-xs">{formatTokenCount(estimatedTokens)}</div>
							{/if}
							{#if !loading && size}
								<div class="text-gray-500 text-xs capitalize">{formatFileSize(size)}</div>
							{:else if !loading}
								<div class="text-gray-500 text-xs capitalize">
									{type}
								</div>
							{/if}
						</div>
					</div>
				</div>
			</Tooltip>
		{/if}
	</button>

	{#if downloadUrl}
		<Tooltip content={$i18n.t('Download')} className="flex shrink-0">
			<a
				href={downloadUrl}
				download={decodeString(name)}
				aria-label={$i18n.t('Download {{name}}', { name: decodeString(name) })}
				class="ml-1 flex w-10 items-center justify-center rounded-lg text-gray-500 hover:bg-gray-100 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-white"
			>
				<ArrowDownTray className="size-4" />
			</a>
		</Tooltip>
	{/if}

	{#if dismissible}
		<div class=" absolute -top-1 -right-1">
			<button
				aria-label={$i18n.t('Remove File')}
				class=" bg-white text-black border border-gray-50 rounded-full {($settings?.highContrastMode ??
				false)
					? ''
					: 'outline-hidden focus:outline-hidden group-hover:visible invisible transition'}"
				type="button"
				on:click|stopPropagation={() => {
					dispatch('dismiss');
				}}
			>
				<XMark className={'size-4'} />
			</button>
		</div>
	{/if}
</div>
