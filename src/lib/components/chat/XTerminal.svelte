<script lang="ts">
	import { onMount, onDestroy, getContext } from 'svelte';
	import { Terminal } from '@xterm/xterm';
	import { FitAddon } from '@xterm/addon-fit';
	import { WebLinksAddon } from '@xterm/addon-web-links';
	import '@xterm/xterm/css/xterm.css';

	import { terminalServers, settings, selectedTerminalId } from '$lib/stores';
	import type { TerminalConnection } from '$lib/apis/terminal';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import Tooltip from '$lib/components/common/Tooltip.svelte';

	const i18n = getContext('i18n');

	export let overlay = false;

	let terminalEl: HTMLDivElement;
	let term: Terminal | null = null;
	let fitAddon: FitAddon | null = null;
	let ws: WebSocket | null = null;
	export let connected = false;
	export let connecting = false;
	let resizeObserver: ResizeObserver | null = null;
	let pingInterval: ReturnType<typeof setInterval> | null = null;
	let connectionGeneration = 0;
	let connectController: AbortController | null = null;
	let sessionCleanup: { url: string; token: string } | null = null;

	const clearPing = () => {
		if (pingInterval) clearInterval(pingInterval);
		pingInterval = null;
	};

	const cleanupSession = async (target: { url: string; token: string } | null) => {
		if (!target) return;
		try {
			await fetch(target.url, {
				method: 'DELETE',
				headers: { Authorization: `Bearer ${target.token}` },
				keepalive: true
			});
		} catch {
			// The terminal server also reaps disconnected sessions.
		}
	};

	// Resolve the active terminal server's info for the WebSocket URL
	const getTerminalInfo = (): { serverId: string; baseUrl: string } | null => {
		// System terminal (admin-configured, has an `id`)
		const systemTerminals = ($terminalServers ?? []).filter((terminal) => terminal.id);
		const systemMatch = systemTerminals.find((terminal) => terminal.id === $selectedTerminalId);
		if (systemMatch?.id) {
			// For system terminals, WS goes through the Open WebUI backend proxy
			return { serverId: systemMatch.id, baseUrl: WEBUI_API_BASE_URL };
		}

		// Direct terminal (user-configured, matched by URL)
		const directTerminals: TerminalConnection[] = ($settings?.terminalServers ?? []).filter(
			(terminal) => terminal.url
		);
		const directMatch = directTerminals.find((terminal) => terminal.url === $selectedTerminalId);
		if (directMatch) {
			// For direct terminals, construct WS URL from the server URL directly
			return { serverId: '__direct__', baseUrl: directMatch.url };
		}

		return null;
	};

	const connect = async () => {
		disconnect();

		const info = getTerminalInfo();
		if (!info) return;

		const generation = connectionGeneration;
		const controller = new AbortController();
		connectController = controller;
		connecting = true;

		const token = localStorage.getItem('token') ?? '';
		let createdCleanupTarget: { url: string; token: string } | null = null;

		try {
			let sessionId: string;
			let wsUrl: string;
			let authToken: string;
			let cleanupTarget: { url: string; token: string };

			if (info.serverId === '__direct__') {
				// Direct connection to open-terminal
				const base = info.baseUrl.replace(/\/$/, '');
				const directTerminals: TerminalConnection[] = ($settings?.terminalServers ?? []).filter(
					(terminal) => terminal.url
				);
				const directMatch = directTerminals.find(
					(terminal) => terminal.url === $selectedTerminalId
				);
				const apiKey = directMatch?.key ?? '';
				authToken = apiKey;

				// Create session
				const res = await fetch(`${base}/api/terminals`, {
					method: 'POST',
					headers: { Authorization: `Bearer ${apiKey}` },
					signal: controller.signal
				});
				if (!res.ok) throw new Error(`Failed to create session: ${res.status}`);
				const session = await res.json();
				sessionId = session.id;
				cleanupTarget = {
					url: `${base}/api/terminals/${encodeURIComponent(sessionId)}`,
					token: apiKey
				};
				createdCleanupTarget = cleanupTarget;
				if (generation !== connectionGeneration || controller.signal.aborted) {
					void cleanupSession(cleanupTarget);
					return;
				}

				const wsBase = base.replace(/^https:/, 'wss:').replace(/^http:/, 'ws:');
				wsUrl = `${wsBase}/api/terminals/${sessionId}`;
			} else {
				// System terminal — proxy through Open WebUI backend
				const base = info.baseUrl.replace(/\/$/, '');
				authToken = token;

				// Create session via proxy
				const res = await fetch(`${base}/terminals/${info.serverId}/api/terminals`, {
					method: 'POST',
					headers: { Authorization: `Bearer ${token}` },
					signal: controller.signal
				});
				if (!res.ok) throw new Error(`Failed to create session: ${res.status}`);
				const session = await res.json();
				sessionId = session.id;
				cleanupTarget = {
					url: `${base}/terminals/${info.serverId}/api/terminals/${encodeURIComponent(sessionId)}`,
					token
				};
				createdCleanupTarget = cleanupTarget;
				if (generation !== connectionGeneration || controller.signal.aborted) {
					void cleanupSession(cleanupTarget);
					return;
				}

				const wsBase = base.replace(/^https:/, 'wss:').replace(/^http:/, 'ws:');
				wsUrl = `${wsBase}/terminals/${info.serverId}/api/terminals/${sessionId}`;
			}

			const socket = new WebSocket(wsUrl);
			sessionCleanup = cleanupTarget;
			ws = socket;
			socket.binaryType = 'arraybuffer';

			socket.onopen = () => {
				if (generation !== connectionGeneration || ws !== socket) {
					socket.close();
					return;
				}
				// First-message auth (no token in URL)
				socket.send(JSON.stringify({ type: 'auth', token: authToken }));
				connected = true;
				connecting = false;
				term?.focus();
				// Send initial resize
				if (term) {
					socket.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }));
				}
				// Keepalive ping to prevent idle timeout from proxies/LBs
				clearPing();
				pingInterval = setInterval(() => {
					if (ws === socket && socket.readyState === WebSocket.OPEN) {
						socket.send(JSON.stringify({ type: 'ping' }));
					}
				}, 25000);
			};

			socket.onmessage = (event) => {
				if (generation !== connectionGeneration || ws !== socket) return;
				if (term) {
					if (event.data instanceof ArrayBuffer) {
						term.write(new Uint8Array(event.data));
					} else {
						term.write(event.data);
					}
				}
			};

			socket.onclose = () => {
				if (generation !== connectionGeneration || ws !== socket) return;
				clearPing();
				if (sessionCleanup === cleanupTarget) sessionCleanup = null;
				void cleanupSession(cleanupTarget);
				ws = null;
				connected = false;
				connecting = false;
				if (term) {
					term.write('\r\n\x1b[90m[Connection closed]\x1b[0m\r\n');
				}
			};

			socket.onerror = () => {
				if (generation !== connectionGeneration || ws !== socket) return;
				clearPing();
				connected = false;
				connecting = false;
			};
		} catch (err) {
			if (generation !== connectionGeneration || controller.signal.aborted) return;
			const cleanupTarget = sessionCleanup ?? createdCleanupTarget;
			sessionCleanup = null;
			void cleanupSession(cleanupTarget);
			connecting = false;
			if (term) {
				term.write(`\r\n\x1b[31m[Error: ${err}]\x1b[0m\r\n`);
			}
		}
	};

	const disconnect = () => {
		connectionGeneration += 1;
		connectController?.abort();
		connectController = null;
		clearPing();
		const cleanupTarget = sessionCleanup;
		sessionCleanup = null;
		void cleanupSession(cleanupTarget);
		if (ws) {
			ws.close();
			ws = null;
		}
		connected = false;
		connecting = false;
	};

	const initTerminal = () => {
		if (!terminalEl || term) return;

		term = new Terminal({
			cursorBlink: true,
			fontSize: 13,
			fontFamily:
				"'JetBrains Mono', 'Fira Code', 'Cascadia Code', Menlo, Monaco, 'Courier New', monospace",
			theme: {
				background: '#1a1b26',
				foreground: '#c0caf5',
				cursor: '#c0caf5',
				cursorAccent: '#1a1b26',
				selectionBackground: '#33467c',
				selectionForeground: '#c0caf5',
				black: '#15161e',
				red: '#f7768e',
				green: '#9ece6a',
				yellow: '#e0af68',
				blue: '#7aa2f7',
				magenta: '#bb9af7',
				cyan: '#7dcfff',
				white: '#a9b1d6',
				brightBlack: '#414868',
				brightRed: '#f7768e',
				brightGreen: '#9ece6a',
				brightYellow: '#e0af68',
				brightBlue: '#7aa2f7',
				brightMagenta: '#bb9af7',
				brightCyan: '#7dcfff',
				brightWhite: '#c0caf5'
			},
			allowProposedApi: true,
			scrollback: 5000
		});

		fitAddon = new FitAddon();
		term.loadAddon(fitAddon);
		term.loadAddon(new WebLinksAddon());

		term.open(terminalEl);

		// Fit after a frame so the container has dimensions
		requestAnimationFrame(() => {
			fitAddon?.fit();
		});

		// Forward keystrokes to WebSocket
		term.onData((data) => {
			if (ws && ws.readyState === WebSocket.OPEN) {
				ws.send(new TextEncoder().encode(data));
			}
		});

		// Forward binary data (e.g. paste with special chars)
		term.onBinary((data) => {
			if (ws && ws.readyState === WebSocket.OPEN) {
				const buffer = new Uint8Array(data.length);
				for (let i = 0; i < data.length; i++) {
					buffer[i] = data.charCodeAt(i) & 0xff;
				}
				ws.send(buffer);
			}
		});

		term.attachCustomKeyEventHandler(() => true);

		// Handle resize
		term.onResize(({ cols, rows }) => {
			if (ws && ws.readyState === WebSocket.OPEN) {
				ws.send(JSON.stringify({ type: 'resize', cols, rows }));
			}
		});

		// Watch container size changes
		resizeObserver = new ResizeObserver(() => {
			requestAnimationFrame(() => {
				fitAddon?.fit();
			});
		});
		resizeObserver.observe(terminalEl);

		// Connection is handled by the reactive block below (which fires
		// when `term` is set here), so we intentionally do NOT call
		// connect() to avoid creating a duplicate WebSocket whose onclose
		// handler would write a spurious "[Connection closed]" message.
	};

	// Reconnect when the selected terminal changes
	$: if ($selectedTerminalId !== undefined && term) {
		// Clear the terminal screen and reconnect to the new server
		disconnect();
		term.clear();
		if ($selectedTerminalId) {
			connect();
		}
	}

	onMount(() => {
		initTerminal();
	});

	onDestroy(() => {
		disconnect();
		resizeObserver?.disconnect();
		term?.dispose();
		term = null;
		fitAddon = null;
	});
</script>

<div class="h-full min-h-0 relative">
	<div
		bind:this={terminalEl}
		class="absolute inset-0 p-1"
		class:pointer-events-none={overlay}
	></div>
</div>
