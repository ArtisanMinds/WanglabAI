<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import { INITIALS_AVATAR_COLOR } from '$lib/utils/avatar';
	import { presenceColor, type WritingPeer, type WritingPosition } from './overleaf/WritingPresence';

	export let projectId: string;
	export let userId: string | undefined;
	export let position: WritingPosition | null;
	export let onPeers: (peers: WritingPeer[]) => void;
	export let onJump: (position: WritingPosition) => void;
	export let onAccessDenied: (projectId: string) => void;
	const i18n = getContext<Writable<I18n>>('i18n');
	let peers: WritingPeer[] = [];
	let socket: WebSocket | undefined;
	let lastSent = '';
	let sendTimer: number | undefined;
	let retryTimer: number | undefined;
	let reconnectDelay = 500;

	function publish(value: WritingPosition | null) {
		if (socket?.readyState !== WebSocket.OPEN) return;
		const update = JSON.stringify({ type: 'position', ...(value ?? { path: null }) });
		if (update === lastSent) return;
		lastSent = update;
		socket.send(update);
	}

	$: if (socket) {
		const value = position;
		clearTimeout(sendTimer);
		sendTimer = window.setTimeout(() => publish(value), 80);
	}
	$: onPeers(peers);

	function connect() {
		const url = new URL(`${WEBUI_API_BASE_URL}/library/tex/projects/${encodeURIComponent(projectId)}/presence`, location.href);
		url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
		const connection = socket = new WebSocket(url);
		connection.onopen = () => {
			lastSent = '';
			connection.send(JSON.stringify({ token: localStorage.token }));
			publish(position);
		};
		connection.onmessage = ({ data }) => {
			const message = JSON.parse(data);
			if (socket === connection && message.type === 'presence') {
				peers = message.peers;
				reconnectDelay = 500;
			}
		};
		connection.onclose = ({ code }) => {
			if (socket !== connection) return;
			socket = undefined;
			peers = [];
			if (code === 4403) onAccessDenied(projectId);
			if (code >= 4400 && code <= 4404) return;
			retryTimer = window.setTimeout(connect, reconnectDelay);
			reconnectDelay = Math.min(5000, reconnectDelay * 2);
		};
	}

	onMount(() => {
		connect();
		return () => {
			clearTimeout(retryTimer);
			clearTimeout(sendTimer);
			const connection = socket;
			socket = undefined;
			connection?.close();
			onPeers([]);
		};
	});
</script>

{#if peers.length}
	<div role="group" aria-label={$i18n.t('Online viewers')}
		class="flex min-h-8 min-w-0 items-center gap-1.5 overflow-x-auto px-0.5 py-0.5">
		{#each peers as peer (peer.id)}
			{@const name = peer.name?.trim() || $i18n.t('Unknown user')}
			{@const label = peer.position ? `${name} · ${peer.position.path}:${peer.position.line}` : name}
			{@const canJump = !!peer.position && peer.id !== userId}
			<Tooltip content={label} allowHTML={false} theme="writing-presence" className="shrink-0"
				tippyOptions={{ trigger: 'mouseenter focusin', appendTo: () => document.body, maxWidth: 'min(20rem, calc(100vw - 1rem))' }}>
				<button type="button" class="presence-avatar grid size-7 shrink-0 place-items-center rounded-full text-[11px] font-semibold"
					style:--writing-presence-accent={presenceColor(peer.color)}
					style:--writing-presence-fill={peer.color === 0 ? INITIALS_AVATAR_COLOR : undefined} aria-label={label} aria-disabled={!canJump}
					on:click={() => { if (canJump && peer.position) onJump(peer.position); }}>
					{Array.from(name.toLocaleUpperCase())[0]}
				</button>
			</Tooltip>
		{/each}
	</div>
{/if}

<style>
	.presence-avatar {
		color: var(--writing-presence-accent);
		border: 1px solid currentColor;
		background-color: color-mix(in srgb, var(--writing-presence-fill, currentColor) var(--writing-presence-tint, 10%), transparent);
	}
	:global(.tippy-box[data-theme='writing-presence']) {
		border: 1px solid rgb(229 231 235 / 80%);
		border-radius: 0.75rem;
		background: rgb(255 255 255 / 90%);
		color: #374151;
		box-shadow: 0 10px 15px -3px rgb(0 0 0 / 10%), 0 4px 6px -4px rgb(0 0 0 / 10%);
		backdrop-filter: blur(4px);
		font-size: 0.75rem;
		overflow-wrap: anywhere;
	}
	:global(.dark .tippy-box[data-theme='writing-presence']) {
		border-color: rgb(55 65 81 / 80%);
		background: rgb(17 24 39 / 90%);
		color: #e5e7eb;
	}
</style>
