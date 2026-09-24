<script lang="ts">
	import { getContext } from 'svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import type { ShortcutDefinition } from '$lib/shortcuts';

	export let shortcut: ShortcutDefinition;
	export let isMac: boolean;

	const i18n = getContext('i18n');

	function formatKey(key: string): string {
		// First, handle special modifier keys which are defined in lowercase
		switch (key) {
			case 'mod':
				return isMac ? '⌘' : 'Ctrl';
			case 'shift':
				return isMac ? '⇧' : 'Shift';
			case 'alt':
				return isMac ? '⌥' : 'Alt';
		}

		// Registry entries name logical keys, matching KeyboardEvent.key.
		const lowerKey = key.toLowerCase();
		switch (lowerKey) {
			case 'backspace':
				return isMac ? '⌫' : 'Backspace';
			case 'delete':
				return isMac ? '⌦' : 'Delete';
			case 'escape':
				return 'Esc';
			case 'enter':
				return isMac ? '↩' : 'Enter';
			case 'click':
				return $i18n.t('Click');
			case 'tab':
				return isMac ? '⇥' : 'Tab';
			case 'arrowup':
				return '↑';
			case 'arrowdown':
				return '↓';
			case 'quote':
				return "'";
			case 'period':
				return '.';
			case 'slash':
				return '/';
			case 'semicolon':
				return ';';
			default:
				// For 'KeyA', 'Digit1', etc., extract the last character.
				if (lowerKey.startsWith('key') || lowerKey.startsWith('digit')) {
					return key.slice(-1).toUpperCase();
				}
				// For anything else, just uppercase it.
				return key.toUpperCase();
		}
	}
</script>

<div class="w-full flex justify-between gap-3">
	<div class="min-w-0 text-sm whitespace-pre-line">
		{#if shortcut.tooltip}
			<Tooltip content={$i18n.t(shortcut.tooltip)}>
				<span class="whitespace-nowrap">
					{$i18n.t(shortcut.name)}<span class="text-xs">&nbsp;*</span>
				</span>
			</Tooltip>
		{:else}
			{$i18n.t(shortcut.name)}
		{/if}
	</div>
	<div class="flex max-w-[65%] flex-wrap justify-end self-start gap-1 text-xs">
		{#each [shortcut.keys, ...(shortcut.alternateKeys ?? [])] as binding, index}
			{#if index > 0}<span class="self-center text-gray-400">/</span>{/if}
			<span class="flex gap-1">
				{#each binding as key}
					<span
						class="h-fit px-1 py-0.5 flex items-start justify-center rounded-sm border border-black/10 capitalize text-gray-600 dark:border-white/10 dark:text-gray-300"
					>
						{formatKey(key)}
					</span>
				{/each}
			</span>
		{/each}
	</div>
</div>
