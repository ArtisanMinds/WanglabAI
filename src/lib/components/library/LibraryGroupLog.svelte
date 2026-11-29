<script context="module" lang="ts">
	import { libraryArticleTypes, type LibraryArticleType } from '$lib/apis/library';
	import { outputRoleLabels } from './LibraryOutputTag.svelte';
	/** `YYYY-MM-DD HH:mm` in Beijing time, independent of the browser time zone. */
	export const beijingTime = (epoch: number) => new Date((epoch + 8 * 3600) * 1000).toISOString().replace('T', ' ').slice(0, 16);
	export const logFieldLabels: Record<string, string> = { note: 'Summary', tags: 'Tags', category: 'Category', created_at: 'Share time',
		member_authors: 'Group member authors', role: 'Group role', published: 'Published', bib: 'Publication information' };
	export function logValue(field: string, value: unknown, translate: (key: string) => string = (key) => key) {
		if (field === 'created_at' && typeof value === 'number') return beijingTime(value);
		if (field === 'role') return value ? translate(outputRoleLabels[value as keyof typeof outputRoleLabels]) : '–';
		if (field === 'bib' && value && typeof value === 'object') {
			const labels: Record<string, string> = {
				title: 'Title', title_translation: 'Translated title', item_type: 'Item type', article_type: 'Article type', doi: 'DOI',
				venue: 'Journal or conference', venue_short: 'Abbreviation', year: 'Year', month: 'Month',
				volume: 'Volume', issue: 'Issue', pages: 'Pages', authors: 'Authors', funding: 'Funding information',
				abstract: 'Abstract', url: 'URL', keywords_zh: 'Chinese keywords', keywords_en: 'English keywords'
			};
			return Object.entries(value).map(([name, detail]) => {
				const formatted = name === 'article_type' && detail ? translate(libraryArticleTypes[detail as LibraryArticleType]) : Array.isArray(detail) ? detail.map(item =>
					typeof item === 'object' ? item?.name || item?.funder || item?.text || '' : item).filter(Boolean).join(', ') : detail;
				return `${translate(labels[name] ?? name)} · ${formatted || '–'}`;
			}).join('\n') || '–';
		}
		return (Array.isArray(value) ? value.join(', ') : String(value ?? '')) || '–';
	}
</script>

<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import ProfileImage from '$lib/components/chat/Messages/ProfileImage.svelte';
	import Selector from '$lib/components/common/Selector.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import LibraryOutputTag from './LibraryOutputTag.svelte';
	import { listGroupLog, type LibraryGroupLogEntry, type LibraryGroupLogFilters } from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let groupId: string;
	export let shareId = '';
	export let members: { user_id: string; name: string }[] = [];
	// Managers also see membership events.
	export let manager = false;

	const actions = [['shared', 'Shared'], ['edited', 'Edited'], ['version', 'New version'], ['removed', 'Removed'],
		['requested', 'Requested'], ['approved', 'Approved'], ['rejected', 'Rejected'], ['stale', 'Outdated request'],
		['supplement_added', 'Supplementary material added'], ['supplement_removed', 'Supplementary material removed'],
		['translation_edited', 'Translation corrected']] as const;
	const memberActions = [['joined', 'Joined'], ['member_added', 'Member added'], ['join_requested', 'Join requested'],
		['join_approved', 'Join approved'], ['join_rejected', 'Join declined'], ['member_removed', 'Member removed'],
		['manager_appointed', 'Manager appointed'], ['manager_removed', 'Manager role removed'], ['main_manager_set', 'Main manager set']] as const;
	let items: LibraryGroupLogEntry[] = [];
	let total = 0;
	let busy = false;
	let generation = 0;
	let member = '';
	let action = '';
	// The group log opens on the last week, which loads fast; one paper's history shows in full.
	const weekAgo = new Date(Date.now() + 8 * 3600 * 1000 - 6 * 86400 * 1000).toISOString().slice(0, 10);
	const defaultSince = shareId ? '' : weekAgo;
	let since = defaultSince;
	let until = '';
	const beijingDay = (value: string, end = false) => value ? Date.parse(`${value}T00:00:00+08:00`) / 1000 + (end ? 86400 : 0) : undefined;
	$: filters = { share_id: shareId || undefined, member: member || undefined, action: action || undefined, since: beijingDay(since), until: beijingDay(until, true) };
	$: void load(groupId, filters);
	$: days = items.reduce((groups: { day: string; entries: LibraryGroupLogEntry[] }[], entry) => {
		const day = beijingTime(entry.at).slice(0, 10);
		if (groups.at(-1)?.day === day) groups.at(-1)!.entries.push(entry);
		else groups.push({ day, entries: [entry] });
		return groups;
	}, []);

	async function load(id: string, query: LibraryGroupLogFilters, append = false) {
		if (append && busy) return;
		const request = ++generation;
		busy = true;
		try {
			const result = await listGroupLog(localStorage.token, id, { ...query, offset: append ? items.length : undefined, limit: 50 });
			if (request !== generation) return;
			items = append ? [...items, ...result.items] : result.items;
			total = result.total;
		} catch (reason) { if (request === generation) toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason))); }
		finally { if (request === generation) busy = false; }
	}
	function sentence(entry: LibraryGroupLogEntry) {
		const values = { name: entry.user_name, requester: entry.requester_name ?? '', title: entry.version?.to.title || entry.share_title, version: entry.version?.to.version, file: entry.supplement?.name ?? '', member: entry.member_name ?? entry.on_behalf_of_name ?? '', page: entry.page };
		const output = entry.collection === 'output';
		const key = {
			shared: output ? (entry.user_id === null ? '“{{title}}” was added to the group papers' : '{{name}} added group paper “{{title}}”')
				: entry.on_behalf_of_name ? '{{name}} shared “{{title}}” on behalf of {{member}}' : '{{name}} shared “{{title}}”',
			edited: output ? '{{name}} edited group paper “{{title}}”' : '{{name}} edited “{{title}}”',
			version: '{{name}} published version {{version}} of “{{title}}”',
			removed: output ? '{{name}} removed group paper “{{title}}”' : '{{name}} removed “{{title}}”',
			requested: entry.request_kind === 'version' ? '{{name}} requested a new version of “{{title}}”' : '{{name}} requested a change to “{{title}}”',
			approved: '{{name}} approved {{requester}}’s request for “{{title}}”',
			rejected: '{{name}} rejected {{requester}}’s request for “{{title}}”',
			stale: '{{requester}}’s request for “{{title}}” is outdated',
			supplement_added: entry.user_id === null ? 'Supplementary material “{{file}}” was added to “{{title}}”'
				: '{{name}} added supplementary material “{{file}}” to “{{title}}”',
			supplement_removed: '{{name}} removed supplementary material “{{file}}” from “{{title}}”',
			translation_edited: '{{name}} corrected the translation of “{{title}}” (p. {{page}})',
			joined: '{{member}} joined the group',
			member_added: '{{name}} added {{member}} to the group',
			join_requested: '{{member}} requested to join the group',
			join_approved: '{{name}} approved {{member}}’s request to join',
			join_rejected: '{{name}} declined {{member}}’s request to join',
			member_removed: '{{name}} removed {{member}} from the group',
			manager_appointed: '{{name}} made {{member}} a manager',
			manager_removed: '{{name}} returned {{member}} to member',
			main_manager_set: '{{member}} became the main manager'
		}[entry.action];
		return $i18n.t(key, values);
	}
</script>

{#if !shareId}
	<div class="mb-3 flex flex-wrap items-center gap-2 text-xs">
		<div class="w-44"><Selector bind:value={member} searchEnabled={members.length > 8} placeholder={$i18n.t('All members')} searchPlaceholder={$i18n.t('Search')}
			items={[{ value: '', label: $i18n.t('All members') }, ...members.map((item) => ({ value: item.user_id, label: item.name }))]} ariaLabel={$i18n.t('Member')} /></div>
		<div class="w-40"><Selector bind:value={action} searchEnabled={false} placeholder={$i18n.t('All actions')}
			items={[{ value: '', label: $i18n.t('All actions') }, ...[...actions, ...(manager ? memberActions : [])].map(([value, label]) => ({ value, label: $i18n.t(label) }))]} ariaLabel={$i18n.t('Action')} /></div>
		<label class="flex items-center gap-1.5 text-gray-500">{$i18n.t('From')}<input type="date" bind:value={since} max={until || undefined} class="rounded-lg bg-gray-50 px-2 py-1.5 text-gray-700 outline-none dark:bg-gray-850 dark:text-gray-200" /></label>
		<label class="flex items-center gap-1.5 text-gray-500">{$i18n.t('To')}<input type="date" bind:value={until} min={since || undefined} class="rounded-lg bg-gray-50 px-2 py-1.5 text-gray-700 outline-none dark:bg-gray-850 dark:text-gray-200" /></label>
		{#if member || action || since !== defaultSince || until}<button type="button" class="rounded-lg px-2 py-1.5 text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => { member = ''; action = ''; since = defaultSince; until = ''; }}>{$i18n.t('Clear')}</button>{/if}
	</div>
{/if}
{#if busy && !items.length}
	<div class="flex min-h-40 items-center justify-center"><Spinner /></div>
{:else}
	<div class="transition-opacity {busy ? 'opacity-60' : ''}">
		{#each days as { day, entries } (day)}
			<section>
				<h3 class="border-b border-gray-100 pb-1.5 pt-3 text-xs font-medium text-gray-500 tabular-nums dark:border-gray-850"><time datetime={day}>{day}</time></h3>
				<ol>
					{#each entries as entry (entry.id)}
						<li class="flex items-start gap-3 py-2.5 text-sm">
							{#if entry.user_id}<ProfileImage userId={entry.user_id} className="mt-0.5 size-5 shrink-0" />{:else}<span class="size-5 shrink-0"></span>{/if}
							<div class="min-w-0 flex-1 space-y-1">
								<p class="break-words leading-snug {entry.share_active ? '' : 'text-gray-400'}">{#if entry.collection === 'output'}<span class="mr-1.5"><LibraryOutputTag role={null} /></span>{/if}{sentence(entry)}</p>
								{#if entry.changes}
									<dl class="space-y-0.5 text-xs">
										{#each Object.entries(entry.changes) as [field, [before, after]]}
											<div class="flex gap-2">
												<dt class="shrink-0 text-gray-500">{$i18n.t(logFieldLabels[field] ?? field)}</dt>
												<dd class="line-clamp-3 min-w-0 whitespace-pre-wrap break-words"><span class="text-gray-400 line-through">{logValue(field, before, (key) => $i18n.t(key))}</span><span class="mx-1 text-gray-400">→</span>{logValue(field, after, (key) => $i18n.t(key))}</dd>
											</div>
										{/each}
									</dl>
								{/if}
								{#if entry.version && entry.version.from.title}<p class="truncate text-xs text-gray-500" title={entry.version.from.title}>{$i18n.t('Previous version: v{{version}} · {{title}}', { version: entry.version.from.version, title: entry.version.from.title })}</p>{/if}
								{#if entry.reason}<p class="text-xs text-gray-500">{$i18n.t(entry.reason)}</p>{/if}
								{#if entry.by_admin_name}<p class="text-xs text-gray-500">{$i18n.t('By site administrator {{name}}', { name: entry.by_admin_name })}</p>{/if}
							</div>
							<time class="shrink-0 pt-0.5 text-xs text-gray-400 tabular-nums" datetime={new Date(entry.at * 1000).toISOString()}>{beijingTime(entry.at).slice(11)}</time>
						</li>
					{/each}
				</ol>
			</section>
		{:else}
			<p class="py-10 text-center text-sm text-gray-500">{$i18n.t('No activity yet')}</p>
		{/each}
	</div>
	{#if items.length < total}
		<div class="flex justify-center py-4"><button type="button" class="rounded-lg px-3 py-1.5 text-sm text-gray-500 hover:bg-gray-100 disabled:opacity-50 dark:hover:bg-gray-850" disabled={busy} on:click={() => load(groupId, filters, true)}>{$i18n.t('Load More')}</button></div>
	{/if}
{/if}
