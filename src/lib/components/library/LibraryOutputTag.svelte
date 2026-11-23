<script context="module" lang="ts">
	import type { LibraryAuthorMark, LibraryOutputRole } from '$lib/apis/library';
	export const outputRoleLabels = { led: 'Led', participated: 'Participated' } as const;

	type Translate = (key: string, values?: { position: string }) => string;
	function position(n: number, language: string) {
		if (!language.startsWith('zh')) {
			return `${n}${[11, 12, 13].includes(n % 100) ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] ?? 'th'}`;
		}
		const digits = '零一二三四五六七八九';
		if (n < 10) return digits[n];
		if (n >= 100) return String(n);
		const tens = Math.floor(n / 10);
		return (tens > 1 ? digits[tens] : '') + '十' + (n % 10 ? digits[n % 10] : '');
	}
	export function authorRoles(author: LibraryAuthorMark, t: Translate, language: string) {
		const rank = author.co_first_rank;
		const byline = author.co_first
			? rank ? t('Co-first ({{position}})', { position: position(rank, language) }) : t('co-first')
			: t('{{position}} author', { position: position(author.index + 1, language) });
		const roles = [byline];
		if (author.corresponding) {
			roles.push(t(author.corresponding_count === 1 ? 'Sole corresponding author'
				: (author.corresponding_count ?? 0) > 1 ? 'Co-corresponding author' : 'corresponding'));
		}
		return roles;
	}
	export function memberSummary(authors: LibraryAuthorMark[], t: Translate, language = 'en') {
		const zh = language.startsWith('zh');
		return authors.map((author) => {
			const marks = authorRoles(author, t, language);
			return zh ? `${author.name}（${marks.join('、')}）` : `${author.name} (${marks.join(', ')})`;
		}).join(' · ');
	}
</script>

<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let role: LibraryOutputRole | null | undefined;
	export let authors: LibraryAuthorMark[] = [];
	$: summary = memberSummary(authors, $i18n.t.bind($i18n), $i18n.language);
</script>

<Tooltip as="span" className="inline-flex shrink-0 items-baseline gap-1.5 text-[11px]" content={summary} allowHTML={false}>
	{#if role}
		<span class={role === 'led' ? 'font-medium text-gray-800 dark:text-gray-200' : 'text-gray-500 dark:text-gray-400'}>{$i18n.t(outputRoleLabels[role])}</span>
	{:else}
		<span class="font-medium text-gray-700 dark:text-gray-300">{$i18n.t('Ours')}</span>
	{/if}
</Tooltip>
