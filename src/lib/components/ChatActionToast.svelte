<script lang="ts">
	import { getContext } from 'svelte';
	import ArchiveBox from '$lib/components/icons/ArchiveBox.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	const i18n = getContext('i18n');

	export let action: 'archive' | 'delete';
	export let message: string;
	export let title = '';
	export let onUndo: (() => void) | undefined = undefined;
	export let onView: (() => void) | undefined = undefined;
	export let onClose: () => void;
</script>

<div class="chat-action-content">
	<span class="chat-action-icon" aria-hidden="true">
		{#if action === 'archive'}
			<ArchiveBox className="size-[18px]" />
		{:else}
			<GarbageBin className="size-[18px]" />
		{/if}
	</span>
	<span class="chat-action-label" {title}>{message}</span>
	{#if onView}
		<button type="button" class="chat-action-view" on:click={onView}>{$i18n.t('View')}</button>
	{/if}
	{#if onUndo}
		<button type="button" class="chat-action-undo" on:click={onUndo}>{$i18n.t('Undo')}</button>
	{/if}
	<button
		type="button"
		class="chat-action-close"
		aria-label={$i18n.t('Close')}
		on:click={onClose}
	>
		<XMark className="size-4" />
	</button>
</div>

<style>
	:global([data-sonner-toast].chat-action-toast) {
		width: 100%;
		padding: 10px 12px;
		border: 1px solid var(--normal-border);
		border-radius: 16px;
		background: var(--normal-bg);
		color: var(--normal-text);
		box-shadow: 0 4px 16px rgb(0 0 0 / 9%), 0 1px 3px rgb(0 0 0 / 3%);
		font-size: 14px;
		letter-spacing: 0;
	}

	.chat-action-content {
		display: flex;
		align-items: center;
		gap: 8px;
		min-height: 32px;
	}

	.chat-action-icon {
		display: flex;
		flex-shrink: 0;
	}

	.chat-action-label {
		flex: 1;
		min-width: 0;
		font-weight: 500;
		line-height: 1.4;
		overflow-wrap: anywhere;
	}

	button {
		flex-shrink: 0;
		min-height: 32px;
		padding: 4px 12px;
		border-radius: 12px;
		font: inherit;
		line-height: 1.4;
		transition: background-color 140ms, color 140ms;
	}

	.chat-action-view {
		background: var(--gray3);
	}

	.chat-action-view:hover {
		background: var(--gray5);
	}

	.chat-action-undo {
		background: var(--normal-text);
		color: var(--normal-bg);
	}

	.chat-action-undo:hover {
		background: var(--gray11);
	}

	.chat-action-close {
		display: grid;
		place-items: center;
		width: 28px;
		padding: 0;
		border-radius: 8px;
		color: var(--gray11);
	}

	.chat-action-close:hover {
		background: var(--gray3);
		color: var(--normal-text);
	}

	button:focus-visible {
		outline: 2px solid var(--gray8);
		outline-offset: 2px;
	}

	:global([data-sonner-toast].chat-action-toast[data-expanded='false'][data-front='false']) .chat-action-content {
		opacity: 0;
		visibility: hidden;
		pointer-events: none;
	}

	@media (prefers-reduced-motion: reduce) {
		button,
		:global([data-sonner-toast].chat-action-toast),
		.chat-action-content {
			transition: none;
		}
	}
</style>
