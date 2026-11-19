<script context="module" lang="ts">
	import type { LibraryAuthorMark, LibraryBib } from '$lib/apis/library';
	/** `YYYY-MM`, or `YYYY` when the month is unknown; empty until the year has four digits. */
	export const composePublished = (year: string, month: string) => (/^\d{4}$/.test(year) ? (month ? `${year}-${month}` : year) : '');
	export const authorMarks = (bib: LibraryBib | undefined): LibraryAuthorMark[] =>
		(bib?.authors ?? []).map((author, index) => ({ index, name: author.name ?? '', first: index === 0,
			co_first: Boolean(author.co_first), corresponding: Boolean(author.corresponding) }));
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
	import Selector from '$lib/components/common/Selector.svelte';
	import LibraryOutputTag, { outputRoleLabels } from './LibraryOutputTag.svelte';
	import type { LibraryOutputRole } from '$lib/apis/library';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let authors: LibraryAuthorMark[] = [];
	export let checked: number[] = [];
	/** Chosen only while the paper has no author list. */
	export let role: LibraryOutputRole | '' = '';
	export let published = '';
	/** Author indices suggested from affiliations; the hint shows while the selection still matches. */
	export let suggested: number[] | null = null;
	export let onEdit: (field: 'authors' | 'role' | 'published') => void = () => {};
	/** Shorter author list and a one-line role hint, for the add-paper dialog. */
	export let compact = false;
	const id = `output-${Math.random().toString(36).slice(2)}`;
	let year = '';
	let month = '';
	$: sync(published);
	function sync(value: string) {
		if (value !== composePublished(year, month)) { year = value.slice(0, 4); month = value.slice(5, 7); }
	}
	function update() {
		published = composePublished(year, month);
		onEdit('published');
	}
	function toggle(index: number) {
		checked = checked.includes(index) ? checked.filter((item) => item !== index) : [...checked, index].sort((a, b) => a - b);
		onEdit('authors');
	}
	const months = [{ value: '', label: '–' }, ...Array.from({ length: 12 }, (_, index) => {
		const value = String(index + 1).padStart(2, '0');
		return { value, label: value };
	})];
	$: matchesSuggestion = !!suggested?.length && suggested.join() === checked.join();
	const marks = (author: LibraryAuthorMark) => [
		author.first ? $i18n.t('First author') : '', author.co_first ? $i18n.t('Co-first author') : '',
		author.corresponding ? $i18n.t('Corresponding author') : ''
	].filter(Boolean).join(' · ');
</script>

<div class="space-y-3 text-xs">
	<!-- One fixed block whether the paper lists its authors, has none yet, or is not chosen. -->
	<div class={compact ? (authors.length ? 'h-[9.25rem]' : 'h-16') : 'h-52'}>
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
							{#if marks(author)}<span class="shrink-0 text-gray-400">{marks(author)}</span>{/if}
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
			{#if compact}<p class="mt-1.5 h-8 text-gray-400">{$i18n.t('Led: a member is first, co-first or corresponding author. Otherwise participated.')}</p>
			{:else}<p class="mt-1.5 flex h-40 items-center justify-center rounded-xl bg-gray-50 px-4 text-center text-gray-400 dark:bg-gray-850">{$i18n.t('Led: a member is first, co-first or corresponding author. Otherwise participated.')}</p>{/if}
		{/if}
	</div>
	<div class="flex items-center justify-between gap-3">
		<span>{$i18n.t('Published')} <span class="text-gray-400">{$i18n.t('optional')}</span></span>
		<div class="flex items-center gap-2">
			<input bind:value={year} on:input={update} inputmode="numeric" maxlength="4" placeholder="YYYY" aria-label={$i18n.t('Publication year')}
				class="w-20 rounded-lg bg-gray-50 px-2.5 py-1.5 text-center tabular-nums outline-none dark:bg-gray-850" />
			<div class="w-20"><Selector bind:value={month} items={months} searchEnabled={false} triggerClassName="!rounded-lg !px-2.5 [&>*]:!text-xs"
				onSelect={(value) => { month = value; update(); }} ariaLabel={$i18n.t('Publication month')} placeholder="MM" /></div>
		</div>
	</div>
</div>
