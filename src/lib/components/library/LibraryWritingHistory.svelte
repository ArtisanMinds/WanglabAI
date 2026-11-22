<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { ArrowLeft, History } from 'lucide-svelte';
	import * as api from '$lib/apis/library/writing';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import LibraryWritingFileIcon from './LibraryWritingFileIcon.svelte';
	import LibraryWorkspaceHeading from './LibraryWorkspaceHeading.svelte';
	import { writingActorColors, type WritingPeer } from './overleaf/WritingPresence';

	export let project: api.WritingProject;
	export let busy: boolean;
	export let editable: boolean;
	export let restoreError: string;
	export let onRestore: (source: api.Source) => void;
	export let onBack: () => void;
	export let onExit: () => void;
	export let peers: WritingPeer[] = [];

	const i18n = getContext<Writable<I18n>>('i18n');
	const labels: Record<api.WritingChange['action'], string> = {
		legacy: 'Saved version', add: 'File added', edit: 'Edited', rename: 'Renamed', delete: 'File deleted', restore: 'Restored',
		project_created: 'Created project', project_cloned: 'Copied project', project_renamed: 'Renamed project',
		project_moved: 'Moved project', project_trashed: 'Moved to Trash', project_restored: 'Restored project'
	};
	let rows: api.WritingChange[] = [], cursor: string | null = null, loading = false, listError = '';
	let active: api.WritingChange | undefined, detail: api.WritingChangeDetail | undefined, detailError = '';
	let compactDetail = false, backButton: HTMLButtonElement, selectedPath: string | undefined;
	let pending: AbortController | undefined;
	const listRequest = new AbortController();
	$: day = new Intl.DateTimeFormat($i18n.language, { timeZone: 'Asia/Shanghai', dateStyle: 'long' });
	$: time = new Intl.DateTimeFormat($i18n.language, { timeZone: 'Asia/Shanghai', timeStyle: 'short' });
	$: stamp = new Intl.DateTimeFormat($i18n.language, { timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'short' });
	$: file = detail?.selected;
	$: restoreContent = file?.after ?? file?.before;
	$: currentVersion = !!file?.restore_path && !!file.revision &&
		project.files.find(source => source.path === file.restore_path)?.revision === file.revision;
	$: restorable = file?.restore_path && file.revision && restoreContent != null && !currentVersion;
	$: lines = diffLines(file?.diff ?? []);
	// Lines are coloured by writer when the change has one actor or the collaboration room recorded who wrote each line.
	$: actorColors = (row: api.WritingChange) => row.actors.length === 1 || row.context?.line_authors
		? writingActorColors(row.actors.map(actor => actor.id), project.owner_id, peers) : new Map<string, string>();
	$: activeColors = active ? actorColors(active) : new Map<string, string>();
	$: lineAuthors = detail?.context?.line_authors;
	$: lineColor = (line: ReturnType<typeof diffLines>[number]) => {
		const side = line.kind === 'added' ? 'after' : line.kind === 'removed' ? 'before' : undefined;
		if (!side || !active) return undefined;
		const number = line[side]!;
		const author = active.actors.length === 1 ? active.actors[0].id
			: lineAuthors?.[side].find(([first, last]) => first <= number && number <= last)?.[2];
		return author ? activeColors.get(author) : undefined;
	};

	function diffLines(diff: string[]) {
		let before = 0, after = 0;
		return diff.slice(2).map((text): { kind: string; text: string; before?: number; after?: number } => {
			const hunk = /^@@ -(\d+)(?:,\d+)? \+(\d+)/.exec(text);
			if (hunk) { before = +hunk[1]; after = +hunk[2]; return { kind: 'hunk', text }; }
			if (text.startsWith('+')) return { kind: 'added', text, after: after++ };
			if (text.startsWith('-')) return { kind: 'removed', text, before: before++ };
			if (text.startsWith('\\')) return { kind: 'context', text };
			return { kind: 'context', text, before: before++, after: after++ };
		});
	}

	function moveTimeline(event: KeyboardEvent) {
		if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
		const buttons = [...(event.currentTarget as HTMLElement).querySelectorAll<HTMLButtonElement>('button[aria-pressed]')];
		const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
		const next = index + (event.key === 'ArrowDown' ? 1 : -1);
		if (index < 0 || !buttons[next]) return;
		event.preventDefault();
		buttons[next].focus();
		void select(rows[next]);
	}

	async function select(row: api.WritingChange, path?: string) {
		pending?.abort();
		const request = pending = new AbortController();
		active = row;
		selectedPath = path ?? row.files[0]?.path;
		detail = undefined;
		detailError = '';
		try {
			const response = await api.projectChange(localStorage.token, project.id, row.id, path, request.signal);
			if (!request.signal.aborted) detail = response;
		} catch (reason) {
			if (!request.signal.aborted) detailError = api.writingErrorMessage(reason, $i18n);
		}
	}
	async function load() {
		loading = true;
		listError = '';
		try {
			const page = await api.projectChanges(localStorage.token, project.id, cursor ?? undefined, listRequest.signal);
			rows = [...rows, ...page.items];
			cursor = page.next_cursor;
			if (!active && rows.length) void select(rows[0]);
		} catch (reason) {
			if (!listRequest.signal.aborted) listError = api.writingErrorMessage(reason, $i18n);
		} finally {
			loading = false;
		}
	}
	onMount(() => { backButton.focus(); void load(); });
	onDestroy(() => { listRequest.abort(); pending?.abort(); onExit(); });
</script>

<section class="history flex h-full min-h-0 min-w-0 flex-col" aria-label={$i18n.t('Version history')}
	on:keydown={event => { if (event.key === 'Escape' && !event.defaultPrevented) { event.preventDefault(); onBack(); } }}>
	<LibraryWorkspaceHeading title={project.title} subtitle={$i18n.t('Version history')} level="h1" standalone>
		<button slot="leading" type="button" bind:this={backButton}
			class="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2 text-sm hover:bg-gray-100 dark:hover:bg-gray-800" on:click={onBack}><ArrowLeft size={16}/>{$i18n.t('Back to editor')}</button>
	</LibraryWorkspaceHeading>
	<div class="history-body min-h-0 flex-1 border-t border-gray-200 dark:border-gray-800" class:compactDetail>
		<section class="changes flex min-h-0 min-w-0 flex-col" aria-label={$i18n.t('Changes')}>
			<div class="flex min-h-10 items-center gap-2 border-b border-gray-200 px-3 py-1 text-sm dark:border-gray-800">
				<button type="button" class="timeline-toggle shrink-0 rounded-md p-1" aria-label={$i18n.t('Version history')} on:click={() => compactDetail = false}><History size={16}/></button>
				{#if active}
					<span class="change-title min-w-0 flex-1 truncate">
						<span class="font-medium">{$i18n.t(labels[active.action])}</span>
						{#if active.created_at}<time class="ml-1.5 text-xs text-gray-500" datetime={new Date(active.created_at * 1000).toISOString()}>{stamp.format(active.created_at * 1000)}</time>{/if}
						{#if active.actors.length}<span class="ml-1.5 text-xs text-gray-500">{#each active.actors as actor, index}<span class:authored={activeColors.has(actor.id)} style:--author={activeColors.get(actor.id)}>{actor.name || $i18n.t('Unknown user')}</span>{index < active.actors.length - 1 ? ', ' : ''}{/each}</span>{/if}
					</span>
				{/if}
				{#if currentVersion}
					<span class="ml-auto shrink-0 px-2 text-xs text-gray-500">{$i18n.t('Current version')}</span>
				{:else if editable && restorable}
					<button type="button" class="ml-auto shrink-0 rounded-md px-2 py-1 hover:bg-gray-100 dark:hover:bg-gray-800" disabled={busy}
						on:click={() => onRestore({path:file.restore_path, revision:file.revision, content:restoreContent})}>{$i18n.t('Restore')}</button>
				{/if}
			</div>
			{#if detailError || restoreError}<p role="alert" class="p-3 text-sm text-red-600">{detailError || restoreError}</p>{/if}
			<div class="change-body flex min-h-0 flex-1">
				{#if active?.files.length}
					<nav class="files min-w-0 overflow-auto border-gray-200 px-2 py-2 dark:border-gray-800" aria-label={$i18n.t('Changed files')}>
						{#each active.files as item (item.path)}
							<button type="button" class="flex min-h-8 min-w-0 shrink-0 items-center gap-1.5 rounded-md px-2 text-left text-sm text-gray-700 hover:bg-gray-100 aria-[current=true]:bg-gray-100 aria-[current=true]:font-semibold dark:text-gray-200 dark:hover:bg-gray-850 dark:aria-[current=true]:bg-gray-850"
								title={item.path} aria-current={selectedPath === item.path || undefined} on:click={() => { if (selectedPath !== item.path || detailError) void select(active, item.path); }}>
								<LibraryWritingFileIcon path={item.path} figure={item.binary} /><span class="truncate">{item.path}</span>
							</button>
						{/each}
					</nav>
				{/if}
				<div class="flex min-h-0 min-w-0 flex-1 flex-col">
					{#if file}
						{#if file.previous_path && file.previous_path !== file.path}<p class="break-all px-3 py-2 text-xs text-gray-500">{file.previous_path} → {file.path}</p>{/if}
						{#if file.too_large}
							<p class="p-3 text-sm text-gray-500">{$i18n.t('File exceeds the text comparison limit')}</p>
						{:else if !file.binary && !file.directory}
							<div class="min-h-0 flex-1 overflow-auto font-mono text-xs leading-5" aria-label={$i18n.t('File changes')}>
								{#each lines as line}
									{@const color = lineColor(line)}
									<div class={'line ' + line.kind} class:authored={color} style:--author={color}><span class="number">{line.before ?? ''}</span><span class="number">{line.after ?? ''}</span><span class="text">{line.text}</span></div>
								{:else}<pre class="text">{file.after ?? file.before ?? ''}</pre>{/each}
							</div>
						{/if}
					{:else if detail}
						{#if detail.context?.title}<p class="break-words p-3 text-sm">{detail.context.previous_title ? detail.context.previous_title + ' → ' : ''}{detail.context.title}</p>{/if}
					{:else if active && !detailError}
						<div class="p-3" role="status" aria-label={$i18n.t('Loading')}><Spinner className="size-4" /></div>
					{/if}
				</div>
			</div>
		</section>
		<aside class="timeline min-h-0 overflow-y-auto border-gray-200 p-2 text-sm dark:border-gray-800" aria-label={$i18n.t('Version history')} on:keydown={moveTimeline}>
			{#each rows as row, index (row.id)}
				{#if row.created_at && (!index || !rows[index-1].created_at || day.format(row.created_at * 1000) !== day.format(rows[index-1].created_at * 1000))}
					<h2 class="px-2 pb-1 pt-3 text-xs font-medium text-gray-500">{day.format(row.created_at * 1000)}</h2>
				{/if}
				<button type="button" class="w-full min-w-0 rounded-lg px-2 py-2 text-left hover:bg-gray-100 aria-pressed:bg-blue-50 dark:hover:bg-gray-850 dark:aria-pressed:bg-blue-950"
					aria-pressed={active?.id === row.id} on:click={() => { compactDetail = true; if (active?.id !== row.id || detailError) void select(row); }}>
					<span class="flex items-baseline justify-between gap-2">
						<span class="min-w-0 truncate font-medium">{$i18n.t(labels[row.action])}</span>
						{#if row.created_at}<time class="shrink-0 text-xs text-gray-500" datetime={new Date(row.created_at * 1000).toISOString()}>{time.format(row.created_at * 1000)}</time>{/if}
					</span>
					{#if row.files.length}<span class="block truncate" title={row.files[0].path}>{row.files[0].path}{row.files.length > 1 ? ' +' + (row.files.length - 1) : ''}</span>{/if}
					{#if row.actors.length}{@const colors = actorColors(row)}<span class="block break-words text-xs text-gray-500">{#each row.actors as actor, index}<span class:authored={colors.has(actor.id)} style:--author={colors.get(actor.id)}>{actor.name || $i18n.t('Unknown user')}</span>{index < row.actors.length - 1 ? ', ' : ''}{/each}</span>{/if}
				</button>
			{/each}
			{#if listError}<p role="alert" class="p-2 text-red-600">{listError}</p>{/if}
			{#if loading}<div class="p-2" role="status" aria-label={$i18n.t('Loading')}><Spinner className="size-4" /></div>
			{:else if cursor || listError}<button class="rounded-md px-2 py-1 hover:bg-gray-100 dark:hover:bg-gray-800" on:click={load}>{$i18n.t(listError ? 'Retry' : 'Load More')}</button>
			{:else if !rows.length}<p class="p-2 text-gray-500">{$i18n.t('No version history')}</p>{/if}
		</aside>
	</div>
</section>

<style>
	.history { container-type: inline-size; }
	.history-body { display:grid; grid-template-columns:minmax(0,1fr) minmax(15rem,26%); }
	.timeline { border-left-width:1px; }
	.timeline-toggle { display:none; }
	.change-title { display:none; }
	.files { display:flex; flex-direction:column; width:clamp(10rem,30%,15rem); flex-shrink:0; border-right-width:1px; }
	.line { display:flex; min-width:100%; width:max-content; }
	.number { flex:none; width:3rem; padding-inline:.5rem; text-align:right; color:var(--color-gray-400); user-select:none; }
	.text { flex:1; margin:0; padding-inline:.75rem; white-space:pre; line-height:inherit; }
	.added { background:rgb(34 197 94/.13); }
	.removed { background:rgb(239 68 68/.13); }
	.authored.added { background:color-mix(in srgb, var(--author) 20%, transparent); }
	.authored.removed { background:color-mix(in srgb, var(--author) 10%, transparent); }
	.authored.removed .text { text-decoration:line-through; text-decoration-color:var(--author); }
	span.authored::before { content:''; display:inline-block; width:.5rem; height:.5rem; margin-right:.25rem; border-radius:9999px; background:var(--author); }
	:global(.dark) .history { --writing-presence-lightness:72%; --writing-owner-color-weight:100%; }
	.hunk { color:var(--color-gray-500); background:rgb(128 128 128/.08); }
	@container (max-width: 900px) {
		.change-body { flex-direction:column; }
		.files { flex-direction:row; width:auto; border-right-width:0; border-bottom-width:1px; }
		.files button { max-width:16rem; }
	}
	@container (max-width: 620px) {
		.history-body { grid-template-columns:minmax(0,1fr); }
		.timeline { border:0; }
		.history-body:not(.compactDetail) .changes,.compactDetail .timeline { display:none; }
		.timeline-toggle { display:inline-flex; }
		.change-title { display:inline; }
	}
</style>
