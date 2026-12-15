<script lang="ts">
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import { settings } from '$lib/stores';
	import { copyToClipboard } from '$lib/utils';
	import { isImageAttachment } from '$lib/utils/tokenEstimation';
	import Markdown from './Messages/Markdown.svelte';
	import Citations from './Messages/Citations.svelte';
	import CodeExecutions from './Messages/CodeExecutions.svelte';
	import Error from './Messages/Error.svelte';
	import FileItem from '../common/FileItem.svelte';
	import FullHeightIframe from '../common/FullHeightIframe.svelte';
	import Image from '../common/Image.svelte';
	import Loader from '../common/Loader.svelte';
	import Spinner from '../common/Spinner.svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import Clipboard from '../icons/Clipboard.svelte';

	const i18n = getContext('i18n');

	export let snapshotId = '';
	export let messages = [];
	export let workspaceFiles = [];
	export let paginateLocally = true;
	export let allowInteractiveEmbeds = true;
	export let shared = false;
	let citationViews = {};
	let visibleCount = 30;
	$: if (snapshotId) visibleCount = 30;

	const sourceNames = (sources) => {
		const names = [];
		for (const source of sources) {
			for (let index = 0; index < (source.document ?? []).length; index++) {
				const metadata = source.metadata?.[index];
				const id = metadata?.source ?? 'N/A';
				names.push(
					metadata?.name ??
						(id.startsWith('http://') || id.startsWith('https://')
							? id
							: (source.source?.name ?? id))
				);
			}
		}
		return [...new Set(names)];
	};

	const imageUrl = (file) => {
		const url = file.url ?? '';
		return url.startsWith('data:') || url.startsWith('http') || url.startsWith('/')
			? url
			: `${WEBUI_API_BASE_URL}/files/${encodeURIComponent(url)}/content`;
	};

	const sharedDownloadUrl = (url: string | undefined, shareId: string) => {
		const prefix = `/api/v1/chats/share/${encodeURIComponent(shareId)}/assets/`;
		if (typeof url !== 'string' || !url.startsWith(prefix)) return null;
		const key = url.slice(prefix.length).split('?')[0];
		return /^[a-f0-9]{32}$/.test(key) ? `${prefix}${key}?attachment=true` : null;
	};

	$: sharedWorkspaceFiles = shared
		? workspaceFiles
				.map((file) => ({ file, download: sharedDownloadUrl(file?.url, snapshotId) }))
				.filter(({ download }) => download)
		: [];

	const copyMessage = async (content: string) => {
		if (await copyToClipboard(content, null, $settings?.copyFormatted ?? false)) {
			toast.success($i18n.t('Copying to clipboard was successful!'));
		} else {
			toast.error($i18n.t('Failed to copy text'));
		}
	};
</script>

<div
	class="mx-auto w-full min-w-0 max-w-5xl space-y-8 px-5 py-6"
	dir={$settings?.chatDirection === 'RTL' ? 'rtl' : $settings?.chatDirection === 'LTR' ? 'ltr' : 'auto'}
>
	{#each paginateLocally ? messages.slice(0, visibleCount) : messages as message (message.id)}
		{@const sources = message.sources ?? message.citations ?? []}
		<article class="group min-w-0" id={`snapshot-${snapshotId}-${message.id}`}>
			<div
				class="mb-2 text-sm font-medium text-gray-500 dark:text-gray-400"
				class:text-right={message.role === 'user'}
			>
				{message.role === 'user'
					? $i18n.t('User')
					: message.modelName || message.model || $i18n.t('Assistant')}
			</div>

			{#if message.files?.length}
				<div class="mb-2 flex min-w-0 flex-col gap-2" class:items-end={message.role === 'user'}>
					{#each message.files as file}
						{#if isImageAttachment(file)}
							<Image
								src={imageUrl(file)}
								alt={file.name ?? ''}
								className="max-w-full"
								imageClassName="max-h-96 max-w-full rounded-lg"
							/>
						{:else}
							<FileItem
								item={file}
								modal={file.type === 'workspace_file'}
								url={file.url}
								downloadUrl={shared ? sharedDownloadUrl(file.url, snapshotId) : null}
								name={file.name}
								type={file.type}
								size={file.size}
								small={true}
								className="w-60 max-w-full"
							/>
						{/if}
					{/each}
				</div>
			{/if}

			{#if message.reasoning}
				<details class="mb-3 text-sm text-gray-500 dark:text-gray-400">
					<summary class="cursor-pointer">{$i18n.t('Thoughts')}</summary>
					<div class="markdown-prose mt-2 min-w-0 break-words">
						<Markdown
							id={`snapshot-${snapshotId}-${message.id}-reasoning`}
							content={message.reasoning}
							editCodeBlock={false}
						/>
					</div>
				</details>
			{/if}
			{#if message.content && message.error !== true}
				<div class="flex" class:justify-end={message.role === 'user'}>
					<div
						class="markdown-prose min-w-0 break-words {message.role === 'user'
							? 'max-w-[90%] rounded-3xl bg-gray-50 px-4 py-1.5 dark:bg-gray-850'
							: 'w-full'}"
					>
						<Markdown
							id={`snapshot-${snapshotId}-${message.id}`}
							content={message.content}
							sourceIds={sourceNames(sources)}
							editCodeBlock={false}
							onSourceClick={(id) => citationViews[message.id]?.showSourceModal(id)}
						/>
					</div>
				</div>
			{/if}
			{#each message.tools ?? [] as tool (tool.id)}
				<details class="my-2 border-l-2 border-gray-200 pl-3 text-sm dark:border-gray-700">
					<summary class="cursor-pointer break-words" class:text-red-600={tool.status === 'error'}>
						{tool.name}
						<span class="text-xs text-gray-500"
							>{$i18n.t(
								tool.status === 'running'
									? 'Running'
									: tool.status === 'error'
										? 'Failed'
										: 'Completed'
							)}</span
						>
					</summary>
					{#if tool.arguments}<pre
							class="my-2 max-h-60 overflow-auto whitespace-pre-wrap break-words text-xs">{tool.arguments}</pre>{/if}
					{#if tool.content}<div class="markdown-prose min-w-0 break-words">
							<Markdown
								id={`snapshot-${snapshotId}-${tool.id}`}
								content={tool.content}
								editCodeBlock={false}
							/>
						</div>{/if}
					{#each tool.files ?? [] as file}
						{#if isImageAttachment(file)}
							<Image
								src={imageUrl(file)}
								alt={file.name ?? ''}
								imageClassName="max-h-96 max-w-full rounded-lg"
							/>
						{:else}
							<FileItem
								item={file}
								modal={file.type === 'workspace_file'}
								url={file.url}
								downloadUrl={shared ? sharedDownloadUrl(file.url, snapshotId) : null}
								name={file.name}
								type={file.type}
								size={file.size}
								small={true}
								className="w-60 max-w-full"
							/>
						{/if}
					{/each}
				</details>
			{/each}

			{#if message.code_executions?.length}
				<CodeExecutions codeExecutions={message.code_executions} />
			{/if}
			{#each message.embeds ?? [] as embed}
				<FullHeightIframe
					src={embed}
					allowScripts={allowInteractiveEmbeds}
					allowForms={allowInteractiveEmbeds}
					allowSameOrigin={allowInteractiveEmbeds &&
						($settings?.iframeSandboxAllowSameOrigin ?? false)}
					allowPopups={allowInteractiveEmbeds}
				/>
			{/each}
			{#if sources.length}
				<Citations
					id={message.id}
					chatId={snapshotId}
					{sources}
					readOnly={true}
					bind:this={citationViews[message.id]}
				/>
			{/if}
			{#if message.error}
				<Error content={message.error.content ?? message.content} />
			{/if}
			{#if message.content}
				<div class="mt-1 flex" class:justify-end={message.role === 'user'}>
					<Tooltip content={$i18n.t('Copy')}>
						<button
							type="button"
							class="flex size-8 items-center justify-center rounded-lg text-gray-400 transition hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-850 dark:hover:text-gray-200"
							aria-label={$i18n.t('Copy')}
							on:click={() => copyMessage(message.content)}
						>
							<Clipboard className="size-4" />
						</button>
					</Tooltip>
				</div>
			{/if}
		</article>
	{/each}
	{#if paginateLocally && visibleCount < messages.length}
		<Loader on:visible={() => (visibleCount = Math.min(visibleCount + 30, messages.length))}>
			<div
				class="flex justify-center py-4"
				role="status"
				aria-label={$i18n.t('Loading conversation')}
			>
				<Spinner className="size-4" />
			</div>
		</Loader>
	{/if}
	{#if sharedWorkspaceFiles.length}
		<section class="border-t border-gray-100 pt-4 dark:border-gray-800">
			<h2 class="mb-3 text-sm font-medium">{$i18n.t('Workspace files')}</h2>
			<ul class="grid grid-cols-1 gap-2 sm:grid-cols-2">
				{#each sharedWorkspaceFiles as { file, download } (download)}
					<li class="min-w-0">
						<FileItem
							item={file}
							modal={true}
							url={download}
							downloadUrl={download}
							name={file.relative_path ?? file.name}
							type="workspace_file"
							size={file.size}
							small={true}
							className="w-full"
						/>
					</li>
				{/each}
			</ul>
		</section>
	{/if}
</div>
