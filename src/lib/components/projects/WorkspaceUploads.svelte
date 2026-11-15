<script lang="ts">
	import { createEventDispatcher, getContext, onDestroy } from 'svelte';
	import { uploadWorkspaceFile, type WorkspaceScope } from '$lib/apis/projects';
	import { formatFileSize } from '$lib/utils';
	import type { UploadItem } from '$lib/utils/workspaceUploadItems';
	import FileTypeIcon from '$lib/components/common/FileTypeIcon.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import ArrowPath from '$lib/components/icons/ArrowPath.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	type Upload = {
		file: File;
		scope: WorkspaceScope;
		directory: string;
		location: string;
		relativePath: string;
		status: 'queued' | 'uploading' | 'complete' | 'error' | 'cancelled';
		progress: number;
		error: string;
		controller: AbortController;
	};
	const i18n = getContext('i18n');
	const dispatch = createEventDispatcher();
	let uploads: Upload[] = [];
	let active = 0;
	let expanded = true;
	let disposed = false;
	let completedTargets: { scope: WorkspaceScope; directory: string }[] = [];
	$: completed = uploads.filter((item) => item.status === 'complete').length;
	$: pending = uploads.some((item) => item.status === 'queued' || item.status === 'uploading');

	export function add(files: UploadItem[], scope: WorkspaceScope, directory: string, location: string) {
		uploads = [
			...uploads,
			...files.map(
				({ file, relativePath }): Upload => ({
					file,
					scope: { ...scope },
					directory,
					relativePath,
					location,
					status: 'queued',
					progress: 0,
					error: '',
					controller: new AbortController()
				})
			)
		];
		expanded = true;
		for (let index = active; index < 3; index++) void next();
	}

	async function next() {
		const item = uploads.find((upload) => upload.status === 'queued');
		if (!item || active >= 3 || disposed) return;
		active++;
		item.status = 'uploading';
		uploads = [...uploads];
		try {
			await uploadWorkspaceFile(localStorage.token, item.scope, item.directory, item.file, {
				relativePath: item.relativePath,
				signal: item.controller.signal,
				onUploadProgress: ({ percent }) => {
					item.progress = percent;
					uploads = [...uploads];
				}
			});
			item.status = 'complete';
			completedTargets.push({ scope: item.scope, directory: item.directory });
		} catch (reason) {
			item.status = item.controller.signal.aborted ? 'cancelled' : 'error';
			item.error = reason instanceof Error ? reason.message : String(reason);
		} finally {
			active--;
			uploads = [...uploads];
			if (!disposed) {
				void next();
				if (active === 0) {
					dispatch('complete', completedTargets);
					if (completedTargets.length) window.dispatchEvent(new CustomEvent('wangh:folders-changed'));
					completedTargets = [];
				}
			}
		}
	}

	function cancel(item: Upload) {
		item.controller.abort();
		item.status = 'cancelled';
		uploads = [...uploads];
	}

	function retry(item: Upload) {
		item.status = 'queued';
		item.progress = 0;
		item.error = '';
		item.controller = new AbortController();
		void next();
	}

	onDestroy(() => {
		disposed = true;
		for (const item of uploads) item.controller.abort();
	});
</script>

{#if uploads.length}
	<section
		class="shrink-0 border-t border-gray-100 dark:border-gray-800"
		aria-label={$i18n.t('Uploads')}
	>
		<div class="flex h-10 items-center gap-2">
			<button
				type="button"
				class="flex min-w-0 flex-1 items-center gap-2 text-sm"
				aria-expanded={expanded}
				on:click={() => (expanded = !expanded)}
			>
				<ChevronDown className="size-3.5 text-gray-400 {expanded ? '' : '-rotate-90'}" />
				{$i18n.t('Uploads')}
				<span class="text-xs text-gray-500">{completed} / {uploads.length}</span>
				{#if pending}<Spinner className="size-3.5 text-gray-400" />{/if}
			</button>
			{#if !pending}
				<IconButton label={$i18n.t('Close')} on:click={() => (uploads = [])}
					><XMark className="size-4" /></IconButton
				>
			{/if}
		</div>
		{#if expanded}
			<ul class="max-h-40 overflow-y-auto pb-2" aria-live="polite">
				{#each uploads as item}
					<li class="flex min-h-11 items-center gap-2 px-1" data-upload-status={item.status}>
						<FileTypeIcon name={item.file.name} />
						<div class="min-w-0 flex-1 py-1">
							<div class="flex items-center gap-2 text-xs">
								<span class="min-w-0 flex-1 truncate" title={item.file.name}>{item.file.name}</span>
								<span class="shrink-0 text-gray-400">{formatFileSize(item.file.size)}</span>
							</div>
							{#if item.status === 'uploading'}
								<div
									class="mt-1.5 h-0.5 overflow-hidden rounded-sm bg-gray-100 dark:bg-gray-800"
									role="progressbar"
									aria-label={item.file.name}
									aria-valuenow={Math.round(item.progress)}
									aria-valuemin="0"
									aria-valuemax="100"
								>
									<div class="h-full bg-blue-500" style:width={`${item.progress}%`}></div>
								</div>
							{:else if item.status === 'error'}
								<p class="break-words text-xs text-red-600 dark:text-red-400">{item.error}</p>
							{:else}
								<div class="truncate text-[11px] text-gray-400" title={item.location}>
									{item.status === 'cancelled'
										? $i18n.t('Cancelled')
										: item.status === 'queued'
											? $i18n.t('Queued')
											: item.location}
								</div>
							{/if}
						</div>
						{#if item.status === 'complete'}
							<span
								class="flex size-8 shrink-0 items-center justify-center text-emerald-600"
								aria-label={$i18n.t('Upload complete')}><Check className="size-4" /></span
							>
						{:else if item.status === 'error' || item.status === 'cancelled'}
							<IconButton label={$i18n.t('Retry')} on:click={() => retry(item)}
								><ArrowPath className="size-4" /></IconButton
							>
						{:else}
							<IconButton label={$i18n.t('Cancel')} on:click={() => cancel(item)}
								><XMark className="size-4" /></IconButton
							>
						{/if}
					</li>
				{/each}
			</ul>
		{/if}
	</section>
{/if}
