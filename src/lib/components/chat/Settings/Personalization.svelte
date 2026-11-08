<script lang="ts">
	import { onMount, getContext } from 'svelte';
	import { toast } from 'svelte-sonner';

	import {
		addMemory,
		clearMemories,
		deleteMemory,
		getMemories,
		getMemorySettings,
		rateMemory,
		setMemoryEnabled,
		updateMemory,
		type MemoryItem,
		type MemorySettings
	} from '$lib/apis/memories';
	import {
		MAX_MEMORY_CHARS,
		filterMemories,
		formatMemoryTime,
		memoryChatHref,
		nextRating,
		normalizeMemoryInput,
		replaceMemory,
		type MemoryFilter
	} from '$lib/utils/userMemory';
	import Switch from '$lib/components/common/Switch.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import SettingLabel from '$lib/components/common/SettingLabel.svelte';
	import SettingRow from '$lib/components/common/SettingRow.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Pencil from '$lib/components/icons/Pencil.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	const i18n = getContext('i18n');

	let settings: MemorySettings | null = null;
	let memories: MemoryItem[] = [];
	let loading = true;
	let saving = false;
	let draft = '';
	let editingId: string | null = null;
	let editingText = '';
	let filter: MemoryFilter = 'all';
	let query = '';
	let showClearConfirm = false;
	const filterOptions: { value: MemoryFilter; label: string }[] = [
		{ value: 'all', label: 'All' },
		{ value: 'useful', label: 'Useful' },
		{ value: 'not_useful', label: 'Not useful' },
		{ value: 'unrated', label: 'Unrated' }
	];

	$: visible = filterMemories(memories, filter, query);
	$: locale = $i18n?.language;

	const fail = (error: unknown) => toast.error(typeof error === 'string' ? error : $i18n.t('Something went wrong'));

	const load = async () => {
		loading = true;
		try {
			[settings, memories] = await Promise.all([
				getMemorySettings(localStorage.token),
				getMemories(localStorage.token)
			]);
		} catch (error) {
			fail(error);
		} finally {
			loading = false;
		}
	};

	const toggle = async (enabled: boolean) => {
		try {
			settings = await setMemoryEnabled(localStorage.token, enabled);
		} catch (error) {
			fail(error);
			settings = await getMemorySettings(localStorage.token).catch(() => settings);
		}
	};

	const add = async () => {
		const content = normalizeMemoryInput(draft);
		if (!content || saving) return;
		saving = true;
		try {
			memories = [await addMemory(localStorage.token, content), ...memories];
			draft = '';
		} catch (error) {
			fail(error);
		} finally {
			saving = false;
		}
	};

	const saveEdit = async (id: string) => {
		const content = normalizeMemoryInput(editingText);
		if (!content) return;
		try {
			memories = replaceMemory(memories, await updateMemory(localStorage.token, id, content));
			editingId = null;
		} catch (error) {
			fail(error);
		}
	};

	const rate = async (memory: MemoryItem, pressed: 1 | -1) => {
		try {
			memories = replaceMemory(
				memories,
				await rateMemory(localStorage.token, memory.id, nextRating(memory.rating, pressed))
			);
		} catch (error) {
			fail(error);
		}
	};

	const remove = async (id: string) => {
		try {
			await deleteMemory(localStorage.token, id);
			memories = memories.filter((memory) => memory.id !== id);
		} catch (error) {
			fail(error);
		}
	};

	const clearAll = async () => {
		try {
			await clearMemories(localStorage.token);
			memories = [];
			settings = await getMemorySettings(localStorage.token);
		} catch (error) {
			fail(error);
		}
	};

	onMount(load);
</script>

<ConfirmDialog
	bind:show={showClearConfirm}
	title={$i18n.t('Clear all memories')}
	message={$i18n.t('All memories and pending extractions will be deleted. This cannot be undone.')}
	onConfirm={clearAll}
/>

<div id="tab-personalization" class="flex h-full min-h-0 flex-col text-sm">
	<div class="min-h-0 flex-1 space-y-5 overflow-y-auto overscroll-contain pr-1">
		<section class="space-y-0.5">
			<h2 class="mb-2 px-2 font-medium">{$i18n.t('Memory')}</h2>
			<SettingRow hover>
				<SettingLabel
					id="user-memory-switch-label"
					label={$i18n.t('Memory')}
					description={$i18n.t(
						'Remember useful facts from your own conversations and recall relevant ones in new replies. Only you can see your memories. Shared conversations are never used.'
					)}
				/>
				{#if settings}
					<Switch
						state={settings.enabled}
						disabled={!settings.available}
						ariaLabelledbyId="user-memory-switch-label"
						on:change={(event) => toggle(event.detail)}
					/>
				{/if}
			</SettingRow>
			{#if settings && !settings.available}
				<p class="px-2 text-xs text-gray-500 dark:text-gray-400">
					{$i18n.t('Memory is disabled by the administrator.')}
				</p>
			{:else if settings?.enabled}
				<p class="px-2 text-xs text-gray-500 dark:text-gray-400">
					{$i18n.t('Each finished reply is summarized once in the background with a low-cost model; this usage is billed to your account.')}
					{#if settings.pending > 0}
						{$i18n.t('{{count}} replies are waiting to be remembered.', { count: settings.pending })}
					{/if}
				</p>
			{/if}
		</section>

		<section class="space-y-2">
			<div class="flex items-center justify-between gap-2 px-2">
				<h2 class="font-medium">
					{$i18n.t('Saved memories')}
					<span class="ml-1 text-xs font-normal text-gray-500">{memories.length}</span>
				</h2>
				<button
					type="button"
					class="text-xs text-gray-500 hover:text-red-600 disabled:opacity-40 dark:text-gray-400 dark:hover:text-red-400"
					disabled={memories.length === 0}
					on:click={() => (showClearConfirm = true)}>{$i18n.t('Clear all')}</button
				>
			</div>

			<form class="flex items-start gap-2 px-2" on:submit|preventDefault={add}>
				<textarea
					class="min-h-9 flex-1 resize-y rounded-lg border border-gray-100 bg-transparent px-3 py-2 text-sm outline-hidden focus:border-gray-300 dark:border-gray-800 dark:focus:border-gray-600"
					rows="1"
					maxlength={MAX_MEMORY_CHARS}
					placeholder={$i18n.t('Add a memory, e.g. "I prefer answers in Chinese with code in Python"')}
					bind:value={draft}
				></textarea>
				<button
					type="submit"
					class="shrink-0 rounded-full bg-black px-3.5 py-1.5 text-sm font-medium text-white transition hover:bg-gray-900 disabled:opacity-40 dark:bg-white dark:text-black dark:hover:bg-gray-100"
					disabled={saving || !draft.trim()}>{$i18n.t('Add')}</button
				>
			</form>

			<div class="flex flex-wrap items-center justify-between gap-2 px-2">
				<SegmentedControl labelledby="user-memory-filter">
					{#each filterOptions as option}
						<button type="button" aria-pressed={filter === option.value} on:click={() => (filter = option.value)}
							>{$i18n.t(option.label)}</button
						>
					{/each}
				</SegmentedControl>
				<input
					class="w-40 rounded-lg border border-gray-100 bg-transparent px-2.5 py-1 text-xs outline-hidden dark:border-gray-800"
					placeholder={$i18n.t('Search')}
					bind:value={query}
				/>
			</div>

			{#if loading}
				<div class="flex justify-center py-6"><Spinner className="size-5" /></div>
			{:else if visible.length === 0}
				<p class="px-2 py-6 text-center text-xs text-gray-500 dark:text-gray-400">
					{$i18n.t('No memories yet.')}
				</p>
			{:else}
				<ul class="space-y-1.5">
					{#each visible as memory (memory.id)}
						<li
							class="rounded-lg border border-gray-100 px-3 py-2 dark:border-gray-850 {memory.rating < 0
								? 'opacity-60'
								: ''}"
						>
							{#if editingId === memory.id}
								<form class="space-y-2" on:submit|preventDefault={() => saveEdit(memory.id)}>
									<textarea
										class="w-full resize-y rounded-md border border-gray-200 bg-transparent px-2 py-1.5 text-sm outline-hidden dark:border-gray-700"
										rows="3"
										maxlength={MAX_MEMORY_CHARS}
										bind:value={editingText}
									></textarea>
									<div class="flex justify-end gap-2 text-xs">
										<button type="button" class="px-2 py-1 text-gray-500" on:click={() => (editingId = null)}
											>{$i18n.t('Cancel')}</button
										>
										<button
											type="submit"
											class="rounded-full bg-black px-3 py-1 font-medium text-white dark:bg-white dark:text-black"
											>{$i18n.t('Save')}</button
										>
									</div>
								</form>
							{:else}
								<div class="flex items-start gap-2">
									<p class="min-w-0 flex-1 whitespace-pre-wrap break-words text-sm">{memory.content}</p>
									<div class="flex shrink-0 items-center">
										<IconButton
											label={$i18n.t('Useful')}
											aria-pressed={memory.rating > 0}
											className={memory.rating > 0 ? 'text-emerald-600 dark:text-emerald-400' : ''}
											on:click={() => rate(memory, 1)}><Check className="size-4" /></IconButton
										>
										<IconButton
											label={$i18n.t('Not useful (will not be recalled)')}
											aria-pressed={memory.rating < 0}
											className={memory.rating < 0 ? 'text-red-600 dark:text-red-400' : ''}
											on:click={() => rate(memory, -1)}><XMark className="size-4" /></IconButton
										>
										<IconButton
											label={$i18n.t('Edit')}
											on:click={() => {
												editingId = memory.id;
												editingText = memory.content;
											}}><Pencil className="size-4" /></IconButton
										>
										<IconButton label={$i18n.t('Delete')} on:click={() => remove(memory.id)}
											><GarbageBin className="size-4" /></IconButton
										>
									</div>
								</div>
								<div class="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-gray-500 dark:text-gray-400">
									<span>{memory.kind === 'manual' ? $i18n.t('Added manually') : $i18n.t('From conversation')}</span>
									{#if memoryChatHref(memory.source_chat_id)}
										<a class="underline-offset-2 hover:underline" href={memoryChatHref(memory.source_chat_id)}
											>{memory.source_chat_title ?? $i18n.t('Source conversation')}</a
										>
									{/if}
									<span>{$i18n.t('Created')} {formatMemoryTime(memory.created_at, locale)}</span>
									<span>{$i18n.t('Recalled {{count}} times', { count: memory.recall_count })}</span>
									{#if memory.last_recalled_at}
										<span>
											{$i18n.t('Last recalled')}
											{#if memoryChatHref(memory.last_recalled_chat_id)}
												<a class="underline-offset-2 hover:underline" href={memoryChatHref(memory.last_recalled_chat_id)}
													>{formatMemoryTime(memory.last_recalled_at, locale)}</a
												>
											{:else}
												{formatMemoryTime(memory.last_recalled_at, locale)}
											{/if}
										</span>
									{/if}
									{#if memory.rating < 0}
										<span class="text-red-600 dark:text-red-400">{$i18n.t('Excluded from recall')}</span>
									{/if}
								</div>
							{/if}
						</li>
					{/each}
				</ul>
			{/if}
		</section>
	</div>
</div>
