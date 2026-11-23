<script context="module" lang="ts">
	import type { LibraryAuthorMark, LibraryOutputRole } from '$lib/apis/library';
	export const outputRoleLabels = { led: 'Led', participated: 'Participated' } as const;

	const zhNumerals = '一二三四五六七八九十';
	/** 'Zhang San (1st, corresponding) · Li Si (3rd)', or 张三（第一、通讯）· 李四（第三）in Chinese. */
	export function memberSummary(authors: LibraryAuthorMark[], t: (key: string) => string, language = 'en') {
		const zh = language.startsWith('zh');
		const ordinal = (n: number) => zh ? `第${n <= 10 ? zhNumerals[n - 1] : n}`
			: `${n}${[11, 12, 13].includes(n % 100) ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] ?? 'th'}`;
		return authors.map((author) => {
			const marks = [author.co_first ? t('co-first') : ordinal(author.index + 1), ...(author.corresponding ? [t('corresponding')] : [])];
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
	$: summary = memberSummary(authors, (key) => $i18n.t(key), $i18n.language);
</script>

<Tooltip as="span" className="inline-flex shrink-0 items-baseline gap-1.5 text-[11px]" content={summary} allowHTML={false}>
	{#if role}
		<span class={role === 'led' ? 'font-medium text-gray-800 dark:text-gray-200' : 'text-gray-500 dark:text-gray-400'}>{$i18n.t(outputRoleLabels[role])}</span>
	{:else}
		<span class="font-medium text-gray-700 dark:text-gray-300">{$i18n.t('Ours')}</span>
	{/if}
</Tooltip>
