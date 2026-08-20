<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import { goto } from '$app/navigation';

	import {
		listWanglabProjectChats,
		type WanglabProject,
		type WanglabProjectChat
	} from '$lib/apis/projects';
	import DshSurface from '$lib/components/chat/DshSurface.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';
	import ChatBubble from '$lib/components/icons/ChatBubble.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { requestDshWorkspace } from '$lib/utils/dshSurface';
	import { isDshBoundChat } from '$lib/utils/wangh';

	const i18n = getContext('i18n');

	export let project: WanglabProject;
	export let onOpenConversation: () => void = () => {};
	export let onClose: () => void = () => {};

	type Phase = 'loading' | 'empty' | 'ready' | 'error';

	let phase: Phase = 'loading';
	let chatId = '';
	let error = '';
	let generation = 0;
	let controller: AbortController | null = null;

	const isDshProjectChat = (item: WanglabProjectChat) =>
		isDshBoundChat(undefined, item.chat);

	const loadProjectChat = async () => {
		const request = ++generation;
		controller?.abort();
		controller = new AbortController();
		phase = 'loading';
		error = '';
		chatId = '';
		try {
			const chats = await listWanglabProjectChats(localStorage.token, project.id, {
				includeArchived: false,
				limit: 100,
				signal: controller.signal
			});
			if (request !== generation) return;
			const existing = chats
				.filter((item) => !item.archived && isDshProjectChat(item))
				.sort((left, right) => right.updated_at - left.updated_at)[0];
			if (existing) {
				chatId = existing.id;
				phase = 'ready';
				return;
			}
			phase = 'empty';
		} catch (reason) {
			if (request !== generation || controller.signal.aborted) return;
			error = reason instanceof Error ? reason.message : String(reason);
			phase = 'error';
		}
	};

	const retry = () => {
		void loadProjectChat();
	};

	const openConversation = () => {
		if (chatId) {
			// Chat.svelte consumes this one-shot presentation intent after model
			// routing, so the project opens in DSH's native workspace explorer.
			requestDshWorkspace(sessionStorage);
			void goto(`/c/${chatId}`);
		} else {
			requestDshWorkspace(sessionStorage);
			onOpenConversation();
			void goto('/');
		}
	};

	onMount(() => {
		void loadProjectChat();
	});

	onDestroy(() => {
		generation += 1;
		controller?.abort();
	});

	const formatBytes = (value: number) => {
		if (!Number.isFinite(value) || value <= 0) return '0 B';
		const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
		const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1);
		const amount = value / 1024 ** index;
		return `${amount >= 10 || index === 0 ? amount.toFixed(0) : amount.toFixed(1)} ${units[index]}`;
	};
</script>

<section class="project-workspace" aria-labelledby="project-workspace-title" data-project-workspace>
	<header class="workspace-header">
		<div class="workspace-identity">
			<span class="workspace-mark" aria-hidden="true"><Folder className="size-4" /></span>
			<div class="workspace-copy">
				<p class="workspace-kicker">{$i18n.t('Workspace')}</p>
				<h2 id="project-workspace-title">{project.name}</h2>
				<p class="workspace-description">
					{project.description || $i18n.t('Private Wanglab project')}
				</p>
			</div>
		</div>
		<button
			type="button"
			class="open-workspace"
			on:click={openConversation}
			aria-label={$i18n.t('Open conversation')}
		>
			<ChatBubble className="size-4" />
			<span>{$i18n.t('Open conversation')}</span>
		</button>
		<button
			type="button"
			class="close-workspace"
			on:click={onClose}
			aria-label={$i18n.t('Close workspace')}
			title={$i18n.t('Close workspace')}
		>
			<XMark className="size-4" />
		</button>
	</header>

	<dl class="workspace-facts">
		<div>
			<dt>{$i18n.t('Storage')}</dt>
			<dd>{formatBytes(project.quota_bytes)}</dd>
		</div>
		<div>
			<dt>{$i18n.t('Access')}</dt>
			<dd>{$i18n.t('Private')}</dd>
		</div>
		<div class="workspace-policy">
			<dt>{$i18n.t('Project')}</dt>
			<dd>{$i18n.t('Project files stay private to this project.')}</dd>
		</div>
	</dl>

	<div class="workspace-surface">
		{#if phase === 'ready' && chatId}
			<DshSurface {chatId} surface="workspace" locale={$i18n.language} />
			{:else if phase === 'error'}
				<div class="workspace-state" role="alert">
					<p>{error}</p>
					<button type="button" on:click={retry}>{$i18n.t('Retry')}</button>
				</div>
			{:else if phase === 'empty'}
				<div class="workspace-state workspace-empty">
					<ChatBubble className="size-5" />
					<span>{$i18n.t('No conversations yet')}</span>
					<button type="button" on:click={openConversation}>{$i18n.t('Open conversation')}</button>
				</div>
			{:else}
				<div class="workspace-state" role="status">
					<Spinner className="size-5" />
					<span>{$i18n.t('Loading')}</span>
				</div>
		{/if}
	</div>
</section>

<style>
	.project-workspace {
		--workspace-border: var(--dsw-alias-border-l2, rgb(0 0 0 / 0.1));
		--workspace-bg: var(--dsw-alias-bg-base, #fff);
		--workspace-subtle: var(--dsw-alias-bg-module-platform, rgb(249 250 251));
		--workspace-code-bg: var(--dsw-alias-markdown-code-block, rgb(249 250 251));
		--workspace-text: var(--dsw-alias-label-primary, rgb(15 17 21));
		--workspace-secondary: var(--dsw-alias-label-secondary, rgb(97 102 107));
		--workspace-muted: var(--dsw-alias-label-tertiary, rgb(129 133 140));
		--workspace-hover: var(--dsw-alias-interactive-bg-hover, rgb(38 49 72 / 0.06));
		--workspace-focus: var(--dsw-alias-brand-primary, rgb(15 17 21));
		display: grid;
		width: 100%;
		min-width: 0;
		border-top: 1px solid var(--workspace-border);
		border-bottom: 1px solid var(--workspace-border);
		background: var(--workspace-bg);
		color: var(--workspace-text);
	}

	.workspace-header {
		display: flex;
		min-width: 0;
		align-items: center;
		justify-content: space-between;
		gap: 1rem;
		padding: 0.875rem 1rem;
		border-bottom: 1px solid var(--workspace-border);
		background: var(--workspace-subtle);
	}

	.workspace-identity,
	.workspace-copy,
	.open-workspace {
		display: flex;
		min-width: 0;
		align-items: center;
	}

	.workspace-identity {
		flex: 1;
		gap: 0.75rem;
	}

	.workspace-copy {
		align-items: flex-start;
		flex-direction: column;
	}

	.workspace-mark {
		display: grid;
		width: 1.875rem;
		height: 1.875rem;
		flex: none;
		place-items: center;
		border: 1px solid var(--workspace-border);
		border-radius: 6px;
		background: var(--workspace-code-bg);
		color: var(--workspace-focus);
	}

	.workspace-kicker,
	.workspace-description,
	.workspace-facts dt,
	.workspace-facts dd {
		margin: 0;
	}

	.workspace-kicker,
	.workspace-facts dt {
		color: var(--workspace-muted);
		font-size: 0.6875rem;
		font-weight: 500;
		line-height: 1rem;
	}

	h2 {
		max-width: 100%;
		margin: 0;
		overflow: hidden;
		font-size: 0.875rem;
		font-weight: 600;
		line-height: 1.25rem;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.workspace-description {
		max-width: min(42rem, 100%);
		overflow: hidden;
		color: var(--workspace-muted);
		font-size: 0.75rem;
		line-height: 1rem;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.open-workspace {
		min-height: 2rem;
		flex: none;
		gap: 0.4rem;
		padding: 0 0.625rem;
		border: 1px solid var(--workspace-border);
		border-radius: 6px;
		background: var(--workspace-bg);
		color: var(--workspace-text);
		font-size: 0.75rem;
		font-weight: 500;
		cursor: pointer;
	}

	.open-workspace:hover,
	.open-workspace:focus-visible {
		background: var(--workspace-hover);
	}

	.close-workspace {
		display: grid;
		width: 2rem;
		height: 2rem;
		flex: none;
		place-items: center;
		padding: 0;
		border: 1px solid var(--workspace-border);
		border-radius: 6px;
		background: var(--workspace-bg);
		color: var(--workspace-secondary);
		cursor: pointer;
	}

	.close-workspace:hover,
	.close-workspace:focus-visible {
		background: var(--workspace-hover);
		color: var(--workspace-text);
	}

	.close-workspace:focus-visible {
		outline: 2px solid var(--workspace-focus);
		outline-offset: 2px;
	}

	.open-workspace:focus-visible {
		outline: 2px solid var(--workspace-focus);
		outline-offset: 2px;
	}

	.workspace-facts {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		margin: 0;
	}

	.workspace-facts > div {
		display: grid;
		gap: 0.125rem;
		min-width: 0;
		padding: 0.75rem 1rem;
		border-right: 1px solid var(--workspace-border);
	}

	.workspace-facts > div:nth-child(2) {
		border-right: 0;
	}

	.workspace-facts .workspace-policy {
		grid-column: 1 / -1;
		border-top: 1px solid var(--workspace-border);
		border-right: 0;
	}

	.workspace-facts dd {
		color: var(--workspace-text);
		font-size: 0.75rem;
		line-height: 1.125rem;
	}

	.workspace-facts > div:not(.workspace-policy) dd {
		font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
		font-variant-numeric: tabular-nums;
	}

	.workspace-surface {
		min-width: 0;
		height: min(720px, calc(100dvh - 8rem));
		min-height: 520px;
		overflow: hidden;
		border-top: 1px solid var(--workspace-border);
	}

	.workspace-state {
		display: flex;
		height: 100%;
		align-items: center;
		justify-content: center;
		gap: 0.5rem;
		padding: 1.5rem;
		color: var(--workspace-muted);
		font-size: 0.75rem;
		text-align: center;
	}

	.workspace-empty {
		flex-direction: column;
	}

	.workspace-state p {
		max-width: 36rem;
	}

	.workspace-state button {
		padding: 0.3rem 0.55rem;
		border: 1px solid var(--workspace-border);
		border-radius: 6px;
		background: var(--workspace-bg);
		color: var(--workspace-text);
		font-size: 0.75rem;
	}

	.workspace-state button:focus-visible {
		outline: 2px solid var(--workspace-focus);
		outline-offset: 2px;
	}

	:global(.dark) .project-workspace {
		--workspace-border: var(--dsw-alias-border-l2, rgb(255 255 255 / 0.12));
		--workspace-bg: var(--dsw-alias-bg-base, rgb(21 21 23));
		--workspace-subtle: var(--dsw-alias-bg-module-platform, rgb(53 54 56));
		--workspace-code-bg: var(--dsw-alias-markdown-code-block, rgb(27 27 28));
		--workspace-text: var(--dsw-alias-label-primary, rgb(249 250 251));
		--workspace-secondary: var(--dsw-alias-label-secondary, rgb(207 211 214));
		--workspace-muted: var(--dsw-alias-label-tertiary, rgb(173 178 184));
		--workspace-hover: var(--dsw-alias-interactive-bg-hover, rgb(255 255 255 / 0.08));
		--workspace-focus: var(--dsw-alias-brand-primary, rgb(249 250 251));
	}

	@media (max-width: 640px) {
		.workspace-header {
			align-items: flex-start;
			flex-direction: column;
		}

		.open-workspace {
			width: 100%;
			justify-content: center;
		}

		.workspace-facts {
			grid-template-columns: 1fr;
		}

		.workspace-facts > div,
		.workspace-facts > div:nth-child(2) {
			border-right: 0;
			border-bottom: 1px solid var(--workspace-border);
		}

		.workspace-facts .workspace-policy {
			border-top: 0;
			border-bottom: 0;
		}

		.workspace-surface {
			height: calc(100dvh - 7rem);
			min-height: 420px;
		}
	}
</style>
