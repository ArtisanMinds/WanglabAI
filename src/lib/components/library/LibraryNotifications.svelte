<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext, onDestroy, onMount } from 'svelte';
	import { Popover } from 'bits-ui';
	import { goto } from '$app/navigation';
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';
	import { user } from '$lib/stores';
	import Bell from '$lib/components/icons/AppNotification.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import {
		listLibraryNotifications, markLibraryNotificationsRead, openGroupShare, type LibraryNotification
	} from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let onPaperRead: (shareId?: string) => void = () => {};

	let items: LibraryNotification[] = [];
	let open = false;
	let trigger: HTMLButtonElement;
	let content: HTMLDivElement;
	let closeButton: HTMLButtonElement;
	let opening = '';
	let timer: ReturnType<typeof setInterval> | null = null;
	let destroyed = false;
	let loading: AbortController | null = null;
	let clearing = false;
	let error = '';
	let loadedAt = 0;
	$: unread = items.filter((item) => !item.read).length;

	function closeOutside(event: PointerEvent) {
		if (!open || event.button !== 0) return;
		const path = event.composedPath();
		if (!path.includes(trigger) && !path.includes(content)) open = false;
	}
	function closeOnEscape(event: KeyboardEvent) {
		if (!open || event.key !== 'Escape' || event.defaultPrevented) return;
		open = false;
		trigger?.focus();
	}

	const requestMessages = { approved: '{{name}} approved your request on “{{title}}”', rejected: '{{name}} rejected your request on “{{title}}”',
		stale: 'Your request on “{{title}}” is outdated', other: '{{name}} replied to your request on “{{title}}”' } as Record<string, string>;
	const describe = (item: LibraryNotification) => $i18n.t(
		item.kind === 'join_request' ? '{{name}} requested to join {{group}}'
			: item.kind === 'request_decided' || item.kind === 'request_replied' ? requestMessages[item.outcome ?? 'other'] ?? requestMessages.other
			: item.kind === 'proposal' ? '{{name}} suggested a term change in {{group}}'
			: item.kind === 'share' ? '{{name}} shared “{{title}}”'
				: item.kind === 'output' ? (item.actor_name === null ? '“{{title}}” was added to the group papers' : '{{name}} added group paper “{{title}}”')
				: item.kind === 'reply' ? '{{name}} replied in {{title}}' : '{{name}} mentioned you in {{title}}',
		{ name: item.actor_name, title: item.title, group: item.group_name });

	async function load(force = false) {
		if (loading || destroyed || document.hidden || (!force && Date.now() - loadedAt < 15000)) return;
		const controller = new AbortController();
		loading = controller;
		try {
			const result = await listLibraryNotifications(localStorage.token, false, controller.signal);
			if (loading !== controller) return;
			items = result.items;
			error = '';
			loadedAt = Date.now();
			const seenKey = `libraryNotificationsSeen:${$user.id}`;
			const seen = Number(localStorage.getItem(seenKey) ?? 0);
			const fresh = items.filter((item) => !item.read && item.created_at > seen);
			if (fresh.length) {
				localStorage.setItem(seenKey, String(Math.max(...fresh.map((item) => item.created_at))));
				toast.info(fresh.length === 1 ? describe(fresh[0]) : $i18n.t('{{count}} new messages', { count: fresh.length }),
					{ action: { label: $i18n.t('View'), onClick: () => fresh.length === 1 ? choose(fresh[0]) : (open = true) } });
			}
		} catch (reason) {
			if (loading === controller) error = $i18n.t(reason instanceof Error ? reason.message : String(reason));
		} finally {
			if (loading === controller) loading = null;
		}
	}
	function recordRead(matches: (item: LibraryNotification) => boolean) {
		loading?.abort();
		loading = null;
		loadedAt = 0;
		items = items.map((item) => !item.read && matches(item) ? { ...item, read: true } : item);
		void load(true);
	}
	export function markPaperRead(shareId: string) {
		recordRead((item) => item.share_id === shareId && (item.kind === 'share' || item.kind === 'output'));
	}
	async function readAll() {
		if (clearing) return;
		clearing = true;
		try {
			await markLibraryNotificationsRead(localStorage.token);
			if (destroyed) return;
			recordRead(() => true);
			onPaperRead();
		}
		catch (reason) {
			if (!destroyed) toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason)));
		}
		finally { clearing = false; }
	}
	async function choose(item: LibraryNotification) {
		if (destroyed || opening || !item.available) return;
		opening = item.id;
		try {
			if (!item.read) {
				await markLibraryNotificationsRead(localStorage.token, [item.id]);
				if (destroyed) return;
				recordRead((entry) => entry.id === item.id);
				if ((item.kind === 'share' || item.kind === 'output') && item.share_id) onPaperRead(item.share_id);
			}
			open = false;
			const tab = item.kind === 'join_request' ? 'members' : item.kind === 'proposal' || !item.share_id ? 'terms'
				: item.kind.startsWith('request_') ? 'requests' : null;
			if (tab) {
				await goto('/library?' + new URLSearchParams({ group: item.group_id, tab }));
			} else if (item.share_id) {
				const paper = await openGroupShare(localStorage.token, item.share_id);
				if (destroyed) return;
				markPaperRead(item.share_id);
				onPaperRead(item.share_id);
				const params = new URLSearchParams({ group: item.group_id, share: item.share_id });
				if (item.kind !== 'share' && item.kind !== 'output') params.set('panel', 'discussion');
				if (item.page_index != null) params.set('page', String(item.page_index + 1));
				await goto(`/library/papers/${encodeURIComponent(paper.id)}?${params}`);
			}
		} catch (reason) {
			if (!destroyed) toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason)));
		}
		finally { opening = ''; }
	}
	const visible = () => { if (document.visibilityState === 'visible') void load(); };
	onMount(() => {
		void load();
		timer = setInterval(() => void load(), 60000);
		document.addEventListener('visibilitychange', visible);
	});
	onDestroy(() => {
		destroyed = true;
		loading?.abort();
		loading = null;
		if (timer) clearInterval(timer);
		if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', visible);
	});
</script>

<svelte:window on:pointerdown|capture={closeOutside} on:keydown={closeOnEscape} />

<Tooltip content={$i18n.t('Messages')} tippyOptions={{ trigger: 'mouseenter' }}>
	<Popover.Root bind:open closeOnEscape={false} closeOnOutsideClick={false} disableFocusTrap openFocus={() => closeButton}
		onOpenChange={(value) => { if (value) void load(); }}>
			<Popover.Trigger bind:el={trigger} type="button" class="relative rounded-lg p-1.5 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Messages')}>
				<Bell className="size-4" />
				{#if unread}<span class="absolute -right-0.5 -top-0.5 min-w-4 rounded-full bg-blue-500 px-1 text-center text-[10px] font-medium leading-4 text-white tabular-nums">{unread}</span>{/if}
			</Popover.Trigger>
			<Popover.Content bind:el={content} align="end" sideOffset={4} strategy="fixed"
				class="z-50 w-80 max-w-[calc(100vw-1rem)] rounded-xl border border-gray-100 bg-white p-2 shadow-lg dark:border-gray-800 dark:bg-gray-900" role="dialog" aria-label={$i18n.t('Messages')}>
				<div class="flex items-center gap-2 px-2 pb-1 text-xs text-gray-500">
					<span class="mr-auto">{$i18n.t('Messages')}</span>
					<button type="button" class="hover:underline disabled:opacity-50" disabled={clearing} on:click={readAll}>{$i18n.t('Mark all as read')}</button>
					<Popover.Close bind:el={closeButton} aria-label={$i18n.t('Close')} title={$i18n.t('Close')}
						class="rounded p-1 hover:bg-gray-100 dark:hover:bg-gray-850"><X className="size-4" /></Popover.Close>
				</div>
				<div class="max-h-96 overflow-y-auto [scrollbar-gutter:stable]">
					{#if error}<p class="px-2 py-2 text-xs" role="alert">{error}</p>{/if}
					{#each items as item (item.id)}
						{@const join = item.kind === 'join_request' && item.available}
						<button class="flex w-full items-start gap-2 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-gray-50 disabled:opacity-60 dark:hover:bg-gray-850 {join ? 'border-l-2 border-amber-400 bg-amber-50/60 dark:bg-amber-500/10' : ''}" disabled={!item.available || Boolean(opening)} on:click={() => choose(item)}>
							<span class="mt-1.5 size-1.5 shrink-0 rounded-full {item.read ? 'bg-transparent' : join ? 'bg-amber-500' : 'bg-blue-500'}"></span>
							<span class="min-w-0 flex-1"><span class="line-clamp-2 {join ? 'font-semibold' : ''}">{describe(item)}</span>{#if item.excerpt}<span class="block {item.kind === 'share' || item.kind === 'output' ? 'line-clamp-2' : 'truncate'} text-xs text-gray-500">{item.excerpt}</span>{/if}{#if item.kind === 'share' || item.kind === 'output'}<span class="block truncate text-xs text-gray-400">{item.group_name}</span>{/if}</span>
							<span class="shrink-0 text-xs text-gray-400">{#if opening === item.id}<Spinner className="size-3" />{:else}{dayjs(item.created_at * 1000).format('MM-DD HH:mm')}{/if}</span>
						</button>
					{:else}{#if loading}<div class="flex justify-center p-3"><Spinner className="size-4" /></div>{:else if !error}<p class="px-2 py-3 text-xs text-gray-500">{$i18n.t('No messages yet')}</p>{/if}{/each}
				</div>
			</Popover.Content>
	</Popover.Root>
</Tooltip>
