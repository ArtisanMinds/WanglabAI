<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';
	import ProfileImage from '$lib/components/chat/Messages/ProfileImage.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Trash from '$lib/components/icons/GarbageBin.svelte';
	import X from '$lib/components/icons/XMark.svelte';
	import { addShareComment, deleteShareComment, listGroupMembers, type LibraryDiscussion, type LibraryGroupComment, type LibraryGroupMember } from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let items: LibraryDiscussion[] = [];
	export let currentPage = 1;
	export let currentUserId = '';
	export let quote = '';
	export let initialShareId = '';
	export let managerGroupIds: string[] = [];
	export let onJump: (page: number) => void;
	let shareId = initialShareId || items[0]?.id || '';
	let previousShareId = '';
	let draft = '';
	let attachPage = true;
	let replyTo: LibraryGroupComment | null = null;
	let posting = false;
	let textarea: HTMLTextAreaElement;
	let members: Record<string, LibraryGroupMember[]> = {};
	let mentioned: Record<string, string> = {};
	let mentionQuery: string | null = null;
	let highlighted = 0;
	$: if (share && !members[share.group_id]) void loadMembers(share.group_id);
	$: roster = share ? members[share.group_id] ?? [] : [];
	$: canMentionAll = roster.some((member) => member.user_id === currentUserId && member.role === 'manager');
	$: suggestions = mentionQuery === null ? [] : [
		...(canMentionAll && ($i18n.t('Everyone').toLowerCase().includes(mentionQuery.toLowerCase()) || 'all'.includes(mentionQuery.toLowerCase())) ? [{ id: 'all', name: $i18n.t('Everyone') }] : []),
		...roster.filter((member) => member.user_id !== currentUserId && member.name.toLowerCase().includes(mentionQuery!.toLowerCase())).map((member) => ({ id: member.user_id, name: member.name }))
	].slice(0, 8);
	async function loadMembers(groupId: string) {
		members[groupId] = [];
		try { members[groupId] = (await listGroupMembers(localStorage.token, groupId)).items; } catch { /* mentions stay unavailable */ }
	}
	function detectMention() {
		const before = draft.slice(0, textarea?.selectionStart ?? draft.length);
		const match = /(?:^|\s)@([^\s@]{0,30})$/.exec(before);
		mentionQuery = match ? match[1] : null; highlighted = 0;
	}
	function pick(item: { id: string; name: string }) {
		const caret = textarea.selectionStart ?? draft.length;
		const before = draft.slice(0, caret).replace(/@([^\s@]{0,30})$/, `@${item.name} `);
		draft = before + draft.slice(caret); mentioned = { ...mentioned, [item.name]: item.id }; mentionQuery = null;
		requestAnimationFrame(() => { textarea.focus(); textarea.setSelectionRange(before.length, before.length); });
	}
	function keydown(event: KeyboardEvent) {
		if (suggestions.length) {
			if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); highlighted = (highlighted + (event.key === 'ArrowDown' ? 1 : suggestions.length - 1)) % suggestions.length; return; }
			if (event.key === 'Enter' || event.key === 'Tab') { event.preventDefault(); pick(suggestions[highlighted]); return; }
			if (event.key === 'Escape') { event.preventDefault(); mentionQuery = null; return; }
		}
		if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) void post();
	}
	$: share = items.find((item) => item.id === shareId) ?? (initialShareId ? undefined : items[0]);
	$: if (share?.id !== previousShareId) {
		if (previousShareId) { draft = ''; replyTo = null; quote = ''; mentioned = {}; mentionQuery = null; }
		previousShareId = share?.id ?? '';
	}
	$: threads = (share?.comments ?? []).filter((comment) => !comment.parent_id).map((comment) => ({
		comment, replies: share.comments.filter((reply) => reply.parent_id === comment.id)
	}));

	async function post() {
		if (!share || !draft.trim() || posting) return;
		const targetShare = share;
		posting = true;
		try {
			const comment = await addShareComment(localStorage.token, targetShare.id, {
				content: draft, parent_id: replyTo?.id ?? null,
				page_index: replyTo ? null : attachPage ? currentPage - 1 : null, quote: replyTo ? null : quote || null,
				mentions: [...new Set(Object.entries(mentioned).filter(([name]) => draft.includes(`@${name}`)).map(([, id]) => id))]
			});
			items = items.map((item) => item.id === targetShare.id ? { ...item, comments: [...item.comments, comment] } : item);
			if (share.id === targetShare.id) { draft = ''; replyTo = null; quote = ''; mentioned = {}; }
		} catch (reason) { toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason))); }
		finally { posting = false; }
	}
	async function remove(comment: LibraryGroupComment) {
		const targetShareId = share.id;
		try {
			await deleteShareComment(localStorage.token, comment.id);
			items = items.map((item) => item.id === targetShareId ? { ...item, comments: item.comments.map((entry) => entry.id === comment.id ? { ...entry, deleted: true, content: '', anchor: null, page_index: null } : entry) } : item);
		} catch (reason) { toast.error($i18n.t(reason instanceof Error ? reason.message : String(reason))); }
	}
</script>

{#if share}
	<div class="flex h-full min-h-0 flex-col text-sm">
		<div class="min-h-0 flex-1 overflow-y-auto px-4 pb-3">
			{#if items.length > 1}<div class="mb-3 flex flex-wrap gap-1">{#each items as item (item.id)}<button class="rounded-lg px-2 py-1 text-xs hover:bg-gray-100 dark:hover:bg-gray-850" aria-pressed={item.id === share.id} class:bg-gray-100={item.id === share.id} class:dark:bg-gray-850={item.id === share.id} on:click={() => shareId = item.id}>{item.group_name}</button>{/each}</div>{/if}
			<div class="border-b border-gray-100 pb-3 text-xs text-gray-500 dark:border-gray-850">
				<div class="flex flex-wrap items-center gap-x-1.5 gap-y-1"><span>{share.group_name}</span>{#if share.user_id !== null}<span>·</span><span class="inline-flex items-center gap-1.5">{#if share.user_id && share.sharer_name}<ProfileImage userId={share.user_id} className="size-4 shrink-0" />{/if}{$i18n.t('Shared by {{name}}', { name: share.sharer_name })}</span>{/if}<span>· {dayjs(share.created_at * 1000).format('YYYY-MM-DD')}</span></div>
				{#if share.note}<p class="mt-2 whitespace-pre-wrap text-sm text-gray-700 dark:text-gray-200">{share.note}</p>{/if}
				{#if share.annotations.length}
					<details class="mt-2"><summary class="cursor-pointer">{$i18n.t('{{count}} highlights', { count: share.annotations.length })}</summary>
						{#each share.annotations as annotation}<button class="mt-2 block w-full border-l-2 border-gray-200 pl-2 text-left dark:border-gray-700" on:click={() => onJump(annotation.page_index + 1)}><span>{$i18n.t('Reading page {{number}}', { number: annotation.page_index + 1 })}</span><span class="mt-0.5 line-clamp-3 block text-gray-700 dark:text-gray-200">{annotation.quote}</span>{#if annotation.content}<span class="mt-0.5 block">{annotation.content}</span>{/if}</button>{/each}
					</details>
				{/if}
			</div>
			{#each threads as thread (thread.comment.id)}
				{#each [thread.comment, ...thread.replies] as comment (comment.id)}
					<div class="group py-2.5 {comment.parent_id ? 'ml-4 border-l border-gray-100 pl-3 dark:border-gray-850' : 'border-b border-gray-50 dark:border-gray-850/60'}">
						<div class="flex items-center gap-2 text-xs text-gray-500">{#if comment.user_id && comment.user_name}<ProfileImage userId={comment.user_id} className="size-5 shrink-0" />{/if}<span class="font-medium text-gray-700 dark:text-gray-200">{comment.user_name}</span><span>{dayjs(comment.created_at * 1000).format('MM-DD HH:mm')}</span>{#if comment.page_index !== null}<button class="rounded px-1 hover:bg-gray-100 dark:hover:bg-gray-850" on:click={() => onJump((comment.page_index ?? 0) + 1)}>{$i18n.t('Reading page {{number}}', { number: (comment.page_index ?? 0) + 1 })}</button>{/if}
							{#if !comment.deleted && (comment.user_id === currentUserId || managerGroupIds.includes(share.group_id))}<button class="ml-auto rounded p-1 opacity-0 hover:bg-gray-100 group-hover:opacity-100 focus:opacity-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Delete')} on:click={() => remove(comment)}><Trash className="size-3" /></button>{/if}</div>
						{#if comment.anchor?.quote}<p class="mt-1 line-clamp-3 border-l-2 border-gray-200 pl-2 text-xs text-gray-500 dark:border-gray-700">{comment.anchor.quote}</p>{/if}
						<p class="mt-1 whitespace-pre-wrap {comment.deleted ? 'text-xs italic text-gray-400' : ''}">{comment.deleted ? $i18n.t('Comment deleted') : comment.content}</p>
						{#if !comment.parent_id && !comment.deleted}<button class="mt-1 text-xs text-gray-500 hover:underline" on:click={() => replyTo = comment}>{$i18n.t('Reply')}</button>{/if}
					</div>
				{/each}
			{:else}<p class="py-6 text-center text-xs text-gray-500">{$i18n.t('No comments yet. Ask a question or note a key finding for the group.')}</p>{/each}
		</div>
		<form class="shrink-0 space-y-2 border-t border-gray-100 p-3 dark:border-gray-850" on:submit|preventDefault={post}>
			{#if replyTo}<div class="flex items-center gap-2 text-xs text-gray-500">{#if replyTo.user_id && replyTo.user_name}<ProfileImage userId={replyTo.user_id} className="size-4 shrink-0" />{/if}<span class="truncate">{$i18n.t('Replying to {{name}}', { name: replyTo.user_name })}</span><button type="button" class="ml-auto rounded p-0.5 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Cancel')} on:click={() => replyTo = null}><X className="size-3" /></button></div>
			{:else if quote}<div class="flex items-start gap-2 text-xs text-gray-500"><p class="line-clamp-2 flex-1 border-l-2 border-gray-200 pl-2 dark:border-gray-700">{quote}</p><button type="button" class="rounded p-0.5 hover:bg-gray-100 dark:hover:bg-gray-850" aria-label={$i18n.t('Remove quote')} on:click={() => quote = ''}><X className="size-3" /></button></div>{/if}
			<div class="relative">
				{#if suggestions.length}<div class="absolute bottom-full left-0 z-10 mb-1 max-h-48 w-56 overflow-y-auto rounded-xl border border-gray-100 bg-white p-1 shadow-lg dark:border-gray-800 dark:bg-gray-900" role="listbox" aria-label={$i18n.t('Mention a member')}>
					{#each suggestions as item, index (item.id)}<button type="button" role="option" aria-selected={index === highlighted} class="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm {index === highlighted ? 'bg-gray-100 dark:bg-gray-850' : ''}" on:mousedown|preventDefault={() => pick(item)}>{#if item.id !== 'all'}<ProfileImage userId={item.id} className="size-5 shrink-0" />{/if}<span class="truncate">@{item.name}</span></button>{/each}
				</div>{/if}
				<textarea bind:this={textarea} bind:value={draft} maxlength="20000" rows="3" class="w-full resize-none rounded-xl bg-gray-50 p-3 text-sm outline-none dark:bg-gray-850" placeholder={$i18n.t(canMentionAll ? 'Write to the group; type @ to mention a member or everyone' : 'Write to the group; type @ to mention a member')} on:input={detectMention} on:click={detectMention} on:blur={() => mentionQuery = null} on:keydown={keydown}></textarea>
			</div>
			<div class="flex items-center gap-2 text-xs text-gray-500">
				{#if !replyTo}<label class="flex items-center gap-1.5"><input type="checkbox" bind:checked={attachPage} />{$i18n.t('Link page {{number}}', { number: currentPage })}</label>{/if}
				<button type="submit" class="ml-auto flex items-center gap-1.5 rounded-lg bg-gray-900 px-3 py-1.5 text-white disabled:opacity-50 dark:bg-white dark:text-gray-900" disabled={posting || !draft.trim()}>{#if posting}<Spinner className="size-3" />{/if}{$i18n.t('Post')}</button>
			</div>
		</form>
	</div>
{/if}
