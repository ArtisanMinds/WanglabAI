<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onDestroy, onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';
	import { user } from '$lib/stores';
	import Bell from '$lib/components/icons/AppNotification.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import LibraryGroup from './LibraryGroup.svelte';
	import {
		listLibraryNotifications, listResearchGroups, markLibraryNotificationsRead, openGroupShare,
		type LibraryGroup as ResearchGroup, type LibraryNotification
	} from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');

	// New shares, mentions, replies, term suggestions, join requests and request decisions reach a research group member while the library is
	// open (polled every minute) or the next time they open it; new ones also show once as a toast.
	// Users outside any research group get no bell.
	const SEEN_KEY = 'libraryNotificationsSeen';
	let items: LibraryNotification[] = [];
	let open = false;
	let opening = '';
	let timer: ReturnType<typeof setInterval> | null = null;
	let inGroup = false;
	let destroyed = false;
	let groupView: { id: string; tab: 'terms' | 'members' | 'requests'; groups: ResearchGroup[] } | null = null;
	let showGroup = false;
	$: unread = items.filter((item) => !item.read).length;

	const requestMessages = { approved: '{{name}} approved your request on “{{title}}”', rejected: '{{name}} rejected your request on “{{title}}”',
		stale: 'Your request on “{{title}}” is outdated', other: '{{name}} replied to your request on “{{title}}”' } as Record<string, string>;
	const describe = (item: LibraryNotification) => $i18n.t(
		item.kind === 'join_request' ? '{{name}} requested to join {{group}}'
			: item.kind === 'request_decided' || item.kind === 'request_replied' ? requestMessages[item.outcome ?? 'other'] ?? requestMessages.other
			: item.kind === 'proposal' ? '{{name}} suggested a term change in {{group}}'
			: item.kind === 'share' ? '{{name}} shared “{{title}}”'
				: item.kind === 'output' ? '{{name}} added group paper “{{title}}”'
				: item.kind === 'reply' ? '{{name}} replied in {{title}}' : '{{name}} mentioned you in {{title}}',
		{ name: item.actor_name, title: item.title, group: item.group_name });

	async function load() {
		try {
			items = (await listLibraryNotifications(localStorage.token)).items;
			const seen = Number(localStorage.getItem(SEEN_KEY) ?? 0);
			const fresh = items.filter((item) => !item.read && item.created_at > seen);
			if (fresh.length) {
				localStorage.setItem(SEEN_KEY, String(Math.max(...fresh.map((item) => item.created_at))));
				toast.info(fresh.length === 1 ? describe(fresh[0]) : $i18n.t('{{count}} new messages', { count: fresh.length }),
					{ action: { label: $i18n.t('View'), onClick: () => fresh.length === 1 ? choose(fresh[0]) : (open = true) } });
			}
		} catch { /* the bell stays as it was */ }
	}
	async function readAll() {
		try { await markLibraryNotificationsRead(localStorage.token); items = items.map((item) => ({ ...item, read: true })); }
		catch (reason) { toast.error(String(reason)); }
	}
	async function choose(item: LibraryNotification) {
		if (opening || !item.available) return;
		opening = item.id;
		try {
			if (!item.read) {
				await markLibraryNotificationsRead(localStorage.token, [item.id]).catch(() => {});
				items = items.map((entry) => entry.id === item.id ? { ...entry, read: true } : entry);
			}
			open = false;
			const tab = item.kind === 'join_request' ? 'members' : item.kind === 'proposal' || !item.share_id ? 'terms'
				: item.kind.startsWith('request_') ? 'requests' : null;
			if (tab) {
				const groups = (await listResearchGroups(localStorage.token)).items;
				groupView = { id: item.group_id, tab, groups }; showGroup = true;
			} else if (item.share_id) {
				const paper = await openGroupShare(localStorage.token, item.share_id);
				const params = new URLSearchParams({ group: item.group_id, share: item.share_id });
				if (item.kind !== 'share' && item.kind !== 'output') params.set('panel', 'discussion');
				if (item.page_index != null) params.set('page', String(item.page_index + 1));
				await goto(`/library/papers/${encodeURIComponent(paper.id)}?${params}`);
			}
		} catch (reason) { toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason))); }
		finally { opening = ''; }
	}
	const visible = () => { if (document.visibilityState === 'visible') void load(); };
	onMount(async () => {
		inGroup = await listResearchGroups(localStorage.token).then((result) => result.items.length > 0, () => false);
		if (!inGroup || destroyed) return;
		void load();
		timer = setInterval(load, 60000);
		document.addEventListener('visibilitychange', visible);
	});
	onDestroy(() => {
		destroyed = true;
		if (timer) clearInterval(timer);
		if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', visible);
	});
</script>

<svelte:window on:keydown={(event) => { if (event.key === 'Escape') open = false; }} />
<Modal bind:show={showGroup} size="xl">
	{#if showGroup && groupView}<div class="h-[80vh]">{#key groupView.id + groupView.tab}<LibraryGroup groupId={groupView.id} groups={groupView.groups} initialTab={groupView.tab} currentUserId={$user?.id ?? ''} />{/key}</div>{/if}
</Modal>
{#if inGroup}
	<div class="relative">
		<Tooltip content={$i18n.t('Messages')}>
			<button class="relative rounded-lg p-1.5 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Messages')} aria-expanded={open} on:click={() => { open = !open; if (open) void load(); }}>
				<Bell className="size-4" />
				{#if unread}<span class="absolute -right-0.5 -top-0.5 min-w-4 rounded-full bg-blue-500 px-1 text-center text-[10px] font-medium leading-4 text-white tabular-nums">{unread > 99 ? '99+' : unread}</span>{/if}
			</button>
		</Tooltip>
		{#if open}
			<!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
			<div class="fixed inset-0 z-40" on:click={() => open = false}></div>
			<div class="absolute right-0 top-full z-50 mt-1 w-80 max-w-[calc(100vw-1rem)] rounded-xl border border-gray-100 bg-white p-2 shadow-lg dark:border-gray-800 dark:bg-gray-900" role="dialog" aria-label={$i18n.t('Messages')}>
				<div class="flex items-center px-2 pb-1 text-xs text-gray-500"><span>{$i18n.t('Messages')}</span>{#if unread}<button class="ml-auto hover:underline" on:click={readAll}>{$i18n.t('Mark all as read')}</button>{/if}</div>
				<div class="max-h-96 overflow-y-auto [scrollbar-gutter:stable]">
					{#each items as item (item.id)}
						{@const join = item.kind === 'join_request' && item.available}
						<button class="flex w-full items-start gap-2 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-gray-50 disabled:opacity-60 dark:hover:bg-gray-850 {join ? 'border-l-2 border-amber-400 bg-amber-50/60 dark:bg-amber-500/10' : ''}" disabled={!item.available || Boolean(opening)} on:click={() => choose(item)}>
							<span class="mt-1.5 size-1.5 shrink-0 rounded-full {item.read ? 'bg-transparent' : join ? 'bg-amber-500' : 'bg-blue-500'}"></span>
							<span class="min-w-0 flex-1"><span class="line-clamp-2 {join ? 'font-semibold' : ''}">{describe(item)}</span>{#if item.excerpt}<span class="block {item.kind === 'share' || item.kind === 'output' ? 'line-clamp-2' : 'truncate'} text-xs text-gray-500">{item.excerpt}</span>{/if}{#if item.kind === 'share' || item.kind === 'output'}<span class="block truncate text-xs text-gray-400">{item.group_name}</span>{/if}</span>
							<span class="shrink-0 text-xs text-gray-400">{#if opening === item.id}<Spinner className="size-3" />{:else}{dayjs(item.created_at * 1000).format('MM-DD HH:mm')}{/if}</span>
						</button>
					{:else}<p class="px-2 py-3 text-xs text-gray-500">{$i18n.t('No messages yet')}</p>{/each}
				</div>
			</div>
		{/if}
	</div>
{/if}
