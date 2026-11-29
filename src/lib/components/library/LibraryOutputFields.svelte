<script context="module" lang="ts">
	import type { LibraryAuthorMark, LibraryBib } from '$lib/apis/library';
	export const authorMarks = (bib: LibraryBib | undefined): LibraryAuthorMark[] => {
		const authors = bib?.authors ?? [];
		const correspondingCount = authors.filter(author => author.corresponding).length;
		let rank = 0;
		return authors.map((author, index) => ({ index, name: author.name ?? '', first: index === 0,
			co_first: Boolean(author.co_first), co_first_rank: author.co_first ? ++rank : null,
			corresponding: Boolean(author.corresponding), corresponding_count: correspondingCount }));
	};
	/** A group paper is led when a member author is first, co-first or corresponding. */
	export const derivedRole = (authors: LibraryAuthorMark[], checked: number[]) =>
		authors.some((author) => checked.includes(author.index) && (author.first || author.co_first || author.corresponding)) ? 'led' : 'participated';
</script>

<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import Checkbox from '$lib/components/common/Checkbox.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import Calendar from '$lib/components/icons/Calendar.svelte';
	import LibraryOutputTag, { authorRoles, outputRoleLabels } from './LibraryOutputTag.svelte';
	import type { LibraryOutputRole } from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let authors: LibraryAuthorMark[] = [];
	export let checked: number[] = [];
	/** Chosen only while the paper has no author list. */
	export let role: LibraryOutputRole | '' = '';
	export let published = '';
	export let showRole = true;
	/** Author indices suggested from affiliations; the hint shows while the selection still matches. */
	export let suggested: number[] | null = null;
	export let onEdit: (field: 'authors' | 'role' | 'published') => void = () => {};
	/** Shorter author list and a one-line role hint, for the add-paper dialog. */
	export let compact = false;
	const id = `output-${Math.random().toString(36).slice(2)}`;
	$: preciseDate = published.length === 10;
	function updatePublished(value: string) {
		published = value;
		onEdit('published');
	}
	function toggle(index: number) {
		checked = checked.includes(index) ? checked.filter((item) => item !== index) : [...checked, index].sort((a, b) => a - b);
		onEdit('authors');
	}
	$: matchesSuggestion = !!suggested?.length && suggested.join() === checked.join();
</script>

<div class="space-y-3 text-xs">
	{#if showRole}
		<div class={authors.length ? (compact ? 'h-[9.25rem]' : 'h-52') : ''}>
			{#if authors.length}
				<div class="flex h-6 items-center justify-between gap-3">
					<span id={id}>{$i18n.t('Which authors are group members?')}</span>
					{#if checked.length}<LibraryOutputTag role={derivedRole(authors, checked)} />{/if}
				</div>
				<ul class="mt-1.5 {compact ? 'h-24' : 'h-40'} overflow-y-auto rounded-xl bg-gray-50 px-3 py-1.5 dark:bg-gray-850" aria-labelledby={id}>
					{#each authors as author (author.index)}
						<li>
							<label class="flex cursor-pointer items-center gap-2 py-1">
								<Checkbox state={checked.includes(author.index) ? 'checked' : 'unchecked'} ariaLabel={author.name} on:change={() => toggle(author.index)} />
								<span class="min-w-0 truncate text-sm">{author.name}</span>
								<span class="text-gray-500">{authorRoles(author, $i18n.t.bind($i18n), $i18n.language).join(' · ')}</span>
							</label>
						</li>
					{/each}
				</ul>
				<p class="mt-1 h-4 text-gray-400">{matchesSuggestion ? $i18n.t('Suggested from author affiliations') : ''}</p>
			{:else}
				<div class="flex h-6 items-center justify-between gap-3">
					<span id={id}>{$i18n.t('Group role')}</span>
					<SegmentedControl labelledby={id}>
						{#each Object.entries(outputRoleLabels) as [option, label] (option)}
							<button type="button" aria-pressed={role === option} on:click={() => { role = option as LibraryOutputRole; onEdit('role'); }}>{$i18n.t(label)}</button>
						{/each}
					</SegmentedControl>
				</div>
			{/if}
		</div>
	{/if}
	<div class="flex min-h-7 items-center justify-between gap-3">
		<label class="shrink-0" for={`${id}-published`}>{$i18n.t('Published')}</label>
		<div class="flex min-w-0 items-center gap-2">
			<SegmentedControl>
				<div class="relative rounded-[5px] focus-within:ring-1 focus-within:ring-gray-400">
					<span aria-hidden="true" class="pointer-events-none flex items-center justify-between gap-2 px-2.5 py-1 text-xs text-gray-500 dark:text-gray-400">
						<span class="tabular-nums">{published || $i18n.t('optional')}</span><Calendar className="size-3.5 shrink-0" />
					</span>
					<input id={`${id}-published`} type="date" value={preciseDate ? published : ''} max="9999-12-31"
						on:click={(event) => event.currentTarget.showPicker?.()}
						on:change={(event) => updatePublished(event.currentTarget.value)}
						class="absolute inset-0 size-full cursor-pointer opacity-0 [color-scheme:light] dark:[color-scheme:dark]" />
				</div>
			</SegmentedControl>
			{#if published}<button type="button" class="rounded px-1 py-1 text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-800" on:click={() => updatePublished('')}>{$i18n.t('Clear')}</button>{/if}
		</div>
	</div>
</div>
