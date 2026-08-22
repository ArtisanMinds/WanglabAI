<script lang="ts">
	import { getContext, onDestroy, onMount } from 'svelte';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';

	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import {
		DSH_MATERIALIZED_MESSAGE,
		DSH_PROMPT_ACCEPTED_MESSAGE,
		isDshFrameMessage,
		isDshReadyMessage
	} from '$lib/utils/dshSurface';

	export let chatId: string;
	export let modelId = '';
	export let surface: 'conversation' | 'workspace' = 'conversation';
	export let locale = '';
	export let onPromptAccepted: (text: string) => void = () => {};
	export let onMaterialized: () => void = () => {};

	type Phase = 'starting' | 'loading' | 'ready' | 'error';

	const i18n: Writable<I18n> = getContext('i18n');
	let frameSource = '';
	let phase: Phase = 'starting';
	let error = '';
	let generation = 0;
	let startupTimer: ReturnType<typeof setTimeout> | null = null;
	let startupHintTimer: ReturnType<typeof setTimeout> | null = null;
	let showStartupHint = false;
	let frame: HTMLIFrameElement | null = null;

	$: workspaceSurface = surface === 'workspace';
	$: dshLocale = String(locale || '')
		.toLowerCase()
		.startsWith('zh')
		? 'zh'
		: 'en';
	$: surfaceQuery = `${workspaceSurface ? 'surface=workspace&' : ''}locale=${dshLocale}${modelId ? `&model=${encodeURIComponent(modelId)}` : ''}`;
	$: surfaceUrl = `${WEBUI_API_BASE_URL}/wanglab/dsh/chats/${encodeURIComponent(chatId)}/?${surfaceQuery}`;
	$: surfaceLabel = $i18n.t(workspaceSurface ? 'Workspace' : 'Conversation');
	// The chat id continues to be the server-verified iframe path; no workspace/session path crosses
	// this browser boundary.
	$: if (frameSource && frameSource !== surfaceUrl) void start();

	const start = async () => {
		const request = ++generation;
		if (startupTimer !== null) {
			clearTimeout(startupTimer);
			startupTimer = null;
		}
		if (startupHintTimer !== null) {
			clearTimeout(startupHintTimer);
			startupHintTimer = null;
		}
		phase = 'starting';
		error = '';
		showStartupHint = false;
		// The iframe request is authenticated by the same-origin HttpOnly token
		// cookie.  Do not preflight the document with fetch(): that used to fetch
		// the complete DSH HTML once and then fetch it again for the iframe,
		// serialising Terminal route discovery and making a cold chat look stuck.
		// Keep one iframe node for the lifetime of this surface. Assigning the
		// same URL directly on retry reloads the document without destroying the
		// DSH session; ordinary Svelte updates therefore never remount the shell.
		if (frame !== null && frameSource === surfaceUrl) {
			frame.src = surfaceUrl;
		} else {
			frameSource = surfaceUrl;
		}
		phase = 'loading';
		// Let the native shell paint first. Only a genuinely cold start gets a
		// small status badge instead of a blocking full-surface overlay.
		startupHintTimer = setTimeout(() => {
			if (request === generation && phase === 'loading') showStartupHint = true;
		}, 700);
		startupTimer = setTimeout(() => {
			if (request !== generation || phase !== 'loading') return;
			error = $i18n.t('Conversation runtime is unavailable');
			phase = 'error';
		}, 30_000);
	};

	const handleFrameError = () => {
		if (phase !== 'loading' && phase !== 'starting') return;
		error = $i18n.t('Conversation runtime is unavailable');
		phase = 'error';
	};

	const handleMessage = (event: MessageEvent) => {
		// The native DSH service emits this only after WangH has admitted the
		// prompt. Keep the source check tight: a chat iframe must not refresh a
		// different sidebar row through a forged window message.
		if (
			isDshFrameMessage(
				event,
				window.origin,
				frame?.contentWindow ?? null,
				DSH_PROMPT_ACCEPTED_MESSAGE
			)
		) {
			onPromptAccepted(typeof event.data.text === 'string' ? event.data.text : '');
			return;
		}
		if (
			isDshFrameMessage(
				event,
				window.origin,
				frame?.contentWindow ?? null,
				DSH_MATERIALIZED_MESSAGE
			)
		) {
			onMaterialized();
			return;
		}
		if (!isDshReadyMessage(event, window.origin, frame?.contentWindow ?? null)) return;
		if (phase === 'loading' || phase === 'starting') phase = 'ready';
		showStartupHint = false;
		if (startupHintTimer !== null) {
			clearTimeout(startupHintTimer);
			startupHintTimer = null;
		}
		if (startupTimer !== null) {
			clearTimeout(startupTimer);
			startupTimer = null;
		}
	};

	const handleOnline = () => {
		if (phase === 'error') void start();
	};

	onMount(() => {
		window.addEventListener('online', handleOnline);
		window.addEventListener('message', handleMessage);
		void start();
	});

	onDestroy(() => {
		generation += 1;
		if (startupTimer !== null) clearTimeout(startupTimer);
		if (startupHintTimer !== null) clearTimeout(startupHintTimer);
		window.removeEventListener('online', handleOnline);
		window.removeEventListener('message', handleMessage);
	});
</script>

<section class="dsh-surface" aria-label={surfaceLabel} data-dsh-surface={surface}>
	<div class="dsh-frame-seat">
		{#if frameSource}
			<iframe
				src={frameSource}
				title={surfaceLabel}
				data-dsh-conversation
				bind:this={frame}
				allow="clipboard-read; clipboard-write"
				referrerpolicy="same-origin"
				on:error={handleFrameError}
			></iframe>
		{/if}

		{#if (phase === 'starting' || phase === 'loading') && showStartupHint}
			<div class="surface-state surface-progress" role="status">
				<Spinner className="size-5" />
				<span>{$i18n.t('Loading conversation')}</span>
			</div>
		{:else if phase === 'error'}
			<div class="surface-state surface-error" role="alert">
				<p>{error}</p>
				<button type="button" on:click={() => void start()}>{$i18n.t('Retry')}</button>
			</div>
		{/if}
	</div>
</section>

<style>
	.dsh-surface {
		--dsh-shell-bg: var(--dsw-alias-bg-base, #fff);
		--dsh-shell-border: var(--dsw-alias-border-l2, rgb(0 0 0 / 0.1));
		--dsh-shell-text: var(--dsw-alias-label-primary, rgb(15 17 21));
		--dsh-shell-muted: var(--dsw-alias-label-tertiary, rgb(129 133 140));
		--dsh-shell-action: var(--dsw-alias-state-business-primary, rgb(65 118 230));
		height: 100%;
		min-height: 0;
		min-width: 0;
		position: relative;
		background: var(--dsh-shell-bg);
	}

	.dsh-frame-seat {
		height: 100%;
		min-height: 0;
		min-width: 0;
		position: relative;
		overflow: hidden;
	}

	iframe {
		display: block;
		width: 100%;
		height: 100%;
		border: 0;
		background: var(--dsh-shell-bg);
	}

	.surface-state {
		position: absolute;
		inset: 0;
		display: flex;
		align-items: center;
		justify-content: center;
		gap: 0.625rem;
		background: var(--dsh-shell-bg);
		color: var(--dsh-shell-muted);
		font-size: 0.8125rem;
	}

	.surface-progress {
		inset: 0.75rem 0.75rem auto auto;
		padding: 0.4rem 0.65rem;
		border: 1px solid var(--dsh-shell-border);
		border-radius: 0.5rem;
		background: color-mix(in srgb, var(--dsh-shell-bg) 90%, transparent);
		box-shadow: var(--dsw-shadow-lv2, 0 6px 18px rgb(15 17 21 / 0.08));
		justify-content: flex-start;
		pointer-events: none;
	}

	.surface-progress :global(svg) {
		width: 1rem;
		height: 1rem;
	}

	.surface-error {
		flex-direction: column;
		padding: 1.5rem;
		text-align: center;
	}
	.surface-error p {
		max-width: 30rem;
	}
	.surface-error button {
		color: var(--dsh-shell-action);
		font-weight: 500;
	}

	:global(.dark) .dsh-surface {
		--dsh-shell-bg: var(--dsw-alias-bg-base, rgb(21 21 23));
		--dsh-shell-border: var(--dsw-alias-border-l2, rgb(255 255 255 / 0.12));
		--dsh-shell-text: var(--dsw-alias-label-primary, rgb(249 250 251));
		--dsh-shell-muted: var(--dsw-alias-label-tertiary, rgb(173 178 184));
		--dsh-shell-action: var(--dsw-alias-state-business-primary, rgb(103 158 254));
	}
</style>
