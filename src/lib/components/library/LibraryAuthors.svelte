<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import { v4 as uuidv4 } from 'uuid';
	import type { LibraryAuthor, LibraryBib } from '$lib/apis/library';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import { authorAffiliations, authorName, libraryAuthorEmail, libraryAuthorOrcid, libraryAuthorMarks, libraryMetadataUrl } from '$lib/utils/library';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let authors: LibraryAuthor[] = [];
	export let affiliations: LibraryBib['affiliations'] = [];
	export let compact = false;
	export let horizontal = false;
	export let editing = -1;
	export let onSelect: ((index: number) => void) | undefined = undefined;
	export let rowClassName = '';
	const instance = uuidv4();
</script>

<div class="author-list {compact ? 'compact' : ''} {rowClassName}" class:horizontal>
	{#each authors as author, index (`${author.id ?? 'author'}:${index}`)}
		{@const names = authorAffiliations(author, affiliations)}
		{@const email = libraryAuthorEmail(author.email)}
		{@const orcid = libraryAuthorOrcid(author.orcid)}
		{@const url = libraryMetadataUrl(author.url)}
		{@const roles = libraryAuthorMarks(author, index)}
		{@const roleLabel = roles.map(role => $i18n.t(role === '+' ? 'First or co-first author' : 'Corresponding author badge')).join(', ')}
		{@const marks = roles.join('').replace('*', '∗')}
		<Tooltip as="span" className={`inline-flex min-w-0 shrink-0 ${compact ? '' : 'max-w-full'}`} elementId={`library-author-${instance}-${index}`} interactive={true} theme="library-author" placement="right-start" tippyOptions={{ appendTo: () => document.body, maxWidth: 'none', popperOptions: { modifiers: [{ name: 'flip', options: { fallbackPlacements: ['left-start'] } }] } }}>
			<button type="button" class="author-chip {compact ? 'compact' : ''}" aria-pressed={onSelect ? editing === index : undefined} on:click={() => onSelect?.(index)}>
				<span class="min-w-0 truncate">{authorName(author) || $i18n.t('New author')}</span>
				{#if roles.length}<sup class="author-roles" aria-label={roleLabel}>{marks}</sup>{/if}
			</button>
			<div slot="tooltip" class="hidden">
				<div id={`library-author-${instance}-${index}`} class="author-card space-y-2 rounded-2xl border border-gray-200/80 bg-white/90 p-3 text-xs leading-relaxed text-gray-700 shadow-lg backdrop-blur-sm dark:border-gray-700/80 dark:bg-gray-900/90 dark:text-gray-200">
					<div class="flex flex-wrap items-center gap-x-2 gap-y-1"><span class="break-words font-medium text-gray-900 dark:text-gray-100">{authorName(author) || $i18n.t('New author')}</span>{#if roles.length}<sup class="author-roles" aria-label={roleLabel}>{marks}</sup>{/if}</div>
					{#each names as name}<p>{name}</p>{/each}
					{#if email}<a class="block break-all underline" href={`mailto:${encodeURIComponent(email).replace('%40', '@')}`}>{email}</a>{/if}
					{#if orcid}<a class="block break-all underline" href={`https://orcid.org/${orcid}`} target="_blank" rel="noopener noreferrer">ORCID {orcid}</a>{/if}
					{#if url}<a class="block break-all underline" href={url} target="_blank" rel="noopener noreferrer">{$i18n.t('Author page')}</a>{/if}
					{#if !names.length && !email && !orcid && !url}<p class="opacity-70">{$i18n.t('No additional author details in this record')}</p>{/if}
				</div>
			</div>
		</Tooltip>
	{/each}
	<slot />
</div>

<style>
	.author-list { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; width: 100%; max-height: 96px; overflow-x: hidden; overflow-y: auto; overscroll-behavior-y: contain; scrollbar-width: thin; }
	.author-list.compact { max-height: 81px; }
	.author-list.horizontal { flex-direction: row; align-items: center; gap: 4px; overflow-x: auto; overflow-y: hidden; overscroll-behavior-x: contain; }
	.author-list :global(> span) { max-width: 100%; }
	.author-chip { display: inline-flex; align-items: center; gap: 8px; min-width: 0; max-width: 100%; min-height: 28px; padding: 3px 8px; border-radius: 8px; font-size: 13px; line-height: 1.35; text-align: left; background: rgb(128 128 128 / .07); }
	.author-chip.compact { max-width: 20rem; min-height: 23px; padding: 2px 6px; font-size: 11px; border-radius: 6px; }
	.horizontal .author-chip { white-space: nowrap; }
	.author-chip:hover, .author-chip[aria-pressed='true'] { background: rgb(128 128 128 / .16); }
	.author-chip:focus-visible { outline: 2px solid #6b7280; outline-offset: 2px; }
	.author-roles { flex-shrink: 0; font-size: 11px; font-weight: 600; line-height: 1; white-space: nowrap; }
	.author-card { width: min(340px, calc(100vw - 24px)); max-height: min(400px, calc(100dvh - 24px)); overflow-y: auto; overflow-wrap: anywhere; overscroll-behavior: contain; }
	:global(.tippy-box[data-theme='library-author']) { background: transparent; }
	:global(.tippy-box[data-theme='library-author'] .tippy-content) { padding: 0; }
</style>
