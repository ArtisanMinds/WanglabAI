<script>
	import { io } from 'socket.io-client';
	import { spring } from 'svelte/motion';
	import { Toaster, toast } from 'svelte-sonner';

	let loadingProgress = spring(0, {
		stiffness: 0.05
	});

	import { onMount, tick, setContext, onDestroy } from 'svelte';
	import {
		config,
		user,
		settings,
		theme,
		WEBUI_NAME,
		WEBUI_VERSION,
		WEBUI_DEPLOYMENT_ID,
		mobile,
		socket,
		chatId,
		chats,
		tags,
		isLastActiveTab,
		isApp,
		appInfo,
		playingNotificationSound
	} from '$lib/stores';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { beforeNavigate } from '$app/navigation';

	import i18n, { initI18n, getLanguages, changeLanguage } from '$lib/i18n';

	import '../tailwind.css';
	import '../app.css';
	import 'tippy.js/dist/tippy.css';

	import { getBackendConfig, getModels, getVersion } from '$lib/apis';
	import { getSessionUser, SessionUserRequestError, userSignOut } from '$lib/apis/auths';
	import { getAllTags } from '$lib/apis/chats';

	import { WEBUI_BASE_URL } from '$lib/constants';
	import { bestMatchingLanguage, removeDetails } from '$lib/utils';
	import { setTextScale } from '$lib/utils/text-scale';
	import { dshUserStoragePrefix } from '$lib/utils/dshStorage';
	import { completionNotificationContent } from '$lib/utils/chatNotification';
	import { DSH_WIRE_VERSION, recoverDshRuntimeConnection } from '$lib/utils/dshSurface';
	import {
		applyChatActivity,
		applyChatOutcome,
		applyChatTitle,
		applyChatUpdatedAt,
		chatCompletionOutcome,
		displayChatTitle,
		markChatSeen,
		reconcileChatStates,
		resetChatState
	} from '$lib/utils/chatState';

	import NotificationToast from '$lib/components/NotificationToast.svelte';
	import AppSidebar from '$lib/components/app/AppSidebar.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { getUserSettings, sanitizeUserSettings } from '$lib/apis/users';
	import dayjs from 'dayjs';
	const unregisterServiceWorkers = async () => {
		if ('serviceWorker' in navigator) {
			try {
				const registrations = await navigator.serviceWorker.getRegistrations();
				await Promise.all(registrations.map((r) => {
					// Docs owns this versioned scope and caches full CJK fonts here.
					// Keep its native cache worker when refreshing the WebUI shell.
					const scope = new URL(r.scope);
					const worker = r.active ?? r.waiting ?? r.installing;
					if (scope.origin === location.origin
						&& /^\/onlyoffice\/\d+\.\d+\.\d+[.-]\w+\/$/.test(scope.pathname)
						&& worker?.scriptURL === `${scope.href}document_editor_service_worker.js`) {
						return;
					}
					return r.unregister();
				}));
				return true;
			} catch (error) {
				console.error('Error unregistering service workers:', error);
				return false;
			}
		}
		return false;
	};

	const showRuntimeUpdate = (destination = location.href) => {
		toast.info($i18n.t('The service has been updated. Refresh this page.'), {
			id: 'wanglab-runtime-update', duration: Infinity,
			action: {
				label: $i18n.t('Refresh'),
				onClick: async () => {
					await unregisterServiceWorkers();
					location.href = destination;
				}
			}
		});
	};

	// Keep resident drafts, Files and inline editors until the user chooses a new document.
	let runtimeWireCompatible = true;
	let runtimeVersionCheck = 0;
	beforeNavigate(({ willUnload, to, cancel }) => {
		if (!willUnload && to?.url && !runtimeWireCompatible) {
			cancel();
			showRuntimeUpdate(to.url.href);
		}
	});

	setContext('i18n', i18n);

	const bc = new BroadcastChannel('active-tab-channel');

	let loaded = false;
	let tokenTimer = null;
	const startupController = new AbortController();
	const mountedCleanups = [];

	let showRefresh = false;

	let heartbeatInterval = null;

	const BREAKPOINT = 768;

	const setupSocket = async (enableWebsocket) => {
		const _socket = io(`${WEBUI_BASE_URL}` || undefined, {
			reconnection: true,
			reconnectionDelay: 1000,
			reconnectionDelayMax: 5000,
			randomizationFactor: 0.5,
			path: '/ws/socket.io',
			transports: enableWebsocket ? ['websocket'] : ['polling', 'websocket'],
			auth: (cb) => cb({ token: localStorage.token })
		});
		await socket.set(_socket);

		_socket.on('connect_error', (err) => {
			console.log('connect_error', err);
			window.dispatchEvent(new Event('wangh:connection-error'));
		});

		_socket.on('connect', () => {
			if (startupController.signal.aborted) return;
			console.log('connected', _socket.id);
			const versionCheck = ++runtimeVersionCheck;
			void recoverDshRuntimeConnection(
				runtimeWireCompatible,
				() => window.dispatchEvent(new Event('wangh:connection-restored')),
				() => getVersion(localStorage.token)
			).then((res) => {
			if (startupController.signal.aborted || versionCheck !== runtimeVersionCheck) return;
			const wasBlocked = !runtimeWireCompatible;
			if (res !== null) {
				if (typeof res.dsh_wire_version === 'string') {
					runtimeWireCompatible = res.dsh_wire_version === DSH_WIRE_VERSION;
				}
				window.dispatchEvent(new CustomEvent('wangh:runtime-version', { detail: res }));
				if (runtimeWireCompatible && wasBlocked) {
					toast.dismiss('wanglab-runtime-update');
					window.dispatchEvent(new Event('wangh:connection-restored'));
				} else if (!runtimeWireCompatible) showRuntimeUpdate();
			}

			const deploymentId = res?.deployment_id ?? null;
			const version = res?.version ?? null;

			if (deploymentId !== null) {
				WEBUI_DEPLOYMENT_ID.set(deploymentId);
			}

			if (version !== null) {
				WEBUI_VERSION.set(version);
			}

			console.log('version', version);
			});

			// Send heartbeat every 30 seconds without waiting for release metadata.
			heartbeatInterval = setInterval(() => {
				if (_socket.connected) {
					console.log('Sending heartbeat');
					_socket.emit('heartbeat', {});
				}
			}, 30000);

			if (localStorage.getItem('token')) {
				// Emit user-join event with auth token
				_socket.emit('user-join', { auth: { token: localStorage.token } });
				reconcileChatStates();
			} else {
				console.warn('No token found in localStorage, user-join event not emitted');
			}
		});

		_socket.on('reconnect_attempt', (attempt) => {
			console.log('reconnect_attempt', attempt);
		});

		_socket.on('reconnect_failed', () => {
			console.log('reconnect_failed');
		});

		_socket.on('disconnect', (reason, details) => {
			console.log(`Socket ${_socket.id} disconnected due to ${reason}`);

			if (heartbeatInterval) {
				clearInterval(heartbeatInterval);
				heartbeatInterval = null;
			}

			if (details) {
				console.log('Additional details:', details);
			}
		});
	};

	const notifiedMessages = new Set();
	let titleOwnerId;
	$: if (titleOwnerId !== $user?.id) {
		titleOwnerId = $user?.id;
		resetChatState();
	}
	// Opening a conversation clears its failed or unread sidebar mark.
	$: markChatSeen($chatId);
	const chatEventHandler = async (event) => {
		const type = event?.data?.type ?? null;
		const data = event?.data?.data ?? null;
		if (type === 'chat:title') {
			if (typeof event.chat_id !== 'string' || typeof data !== 'string' || !data.trim()) return;
			applyChatTitle(event.chat_id, data);
			return;
		}
		if (type === 'chat:active') {
			applyChatActivity(event.chat_id, data?.active);
			applyChatUpdatedAt(event.chat_id, data?.updated_at);
			if (data?.active === false) reconcileChatStates([event.chat_id]);
			return;
		}
		if (type === 'chat:tags') {
			if (event.chat_id !== $chatId) tags.set(await getAllTags(localStorage.token));
			return;
		}
		if (type === 'chat:message:error') {
			// DSH and middleware failures end with this event instead of a done completion.
			applyChatOutcome(event.chat_id, 'failed');
			return;
		}
		if (type !== 'chat:completion' || data?.done !== true) return;
		reconcileChatStates([event.chat_id]);
		const outcome = chatCompletionOutcome(data);
		applyChatOutcome(event.chat_id, outcome);
		if (!$isLastActiveTab) return;
		if (outcome === 'cancelled') return;
		const failed = outcome === 'failed';
		const conversationNotifications = $settings.chatNotifications ?? true;
		if (!conversationNotifications) return;
		const messageId = event.message_id || data.id;
		const notificationId = data.notification_id || (messageId ? `${event.chat_id}:${messageId}` : null);
		if (notificationId) {
			if (notifiedMessages.has(notificationId)) return;
			notifiedMessages.add(notificationId);
			if (notifiedMessages.size > 512) notifiedMessages.delete(notifiedMessages.values().next().value);
		}

		const windowInactive = document.visibilityState !== 'visible';
		const notify = event.chat_id !== $chatId || windowInactive;
		if (!notify) return;
		if (
			!$playingNotificationSound &&
			navigator.userActivation?.hasBeenActive !== false
		) {
			playingNotificationSound.set(true);
			const audio = new Audio('/audio/notification.mp3');
			const finished = () => playingNotificationSound.set(false);
			audio.onended = finished;
			audio.onerror = finished;
			void audio.play().catch(finished);
		}
		const displayTitle = displayChatTitle(
			data.title || $chats?.find((chat) => chat.id === event.chat_id)?.title, $i18n.t('New Chat'));
		const displayContent = completionNotificationContent(removeDetails(data.content ?? '', [
			'reasoning',
			'code_interpreter',
			'tool_calls'
		]), $i18n.t(failed ? 'Response failed' : 'Response complete'), $i18n.t('Image generated'));
		let manualDismiss = data.requireInteraction === true;
		if (!manualDismiss && data.notification_id?.startsWith('dsh:') && $user?.id) {
			const prefix = dshUserStoragePrefix($user.id);
			try {
				const key = prefix + event.chat_id + '.dsh-notification.v4';
				const residentKey = sessionStorage.getItem(key);
				manualDismiss = JSON.parse(localStorage.getItem(residentKey?.startsWith(prefix) ? residentKey : key))?.requireInteraction === true;
			} catch { /* Private browsing may disable local storage. */ }
		}
		toast.custom(NotificationToast, {
			componentProps: {
				chatId: event.chat_id,
				onClick: () => goto(`/c/${event.chat_id}`),
				content: displayContent,
				title: displayTitle
			},
			duration: manualDismiss ? Infinity : 15000,
			unstyled: true
		});
	};
	const TOKEN_EXPIRY_BUFFER = 60; // seconds
	setContext('chatEventHandler', chatEventHandler);
	const checkTokenExpiry = async () => {
		const exp = $user?.expires_at; // token expiry time in unix timestamp
		const now = Math.floor(Date.now() / 1000); // current time in unix timestamp

		if (!exp) {
			// If no expiry time is set, do nothing
			return;
		}

		if (now >= exp - TOKEN_EXPIRY_BUFFER) {
			const res = await userSignOut();
			user.set(null);
			localStorage.removeItem('token');

			location.href = res?.redirect_url ?? '/auth';
		}
	};

	onMount(async () => {
		// The embedded reader receives authorized bytes from its parent; it needs no app session or socket.
		if (location.pathname === '/pdf-reader' && window.parent !== window) {
			initI18n(localStorage.locale);
			window.applyTheme?.();
			theme.set(localStorage.theme ?? 'system');
			document.getElementById('splash-screen')?.remove();
			loaded = true;
			return;
		}
		let touchstartY = 0;

		function isNavOrDescendant(el) {
			const nav = document.querySelector('nav'); // change selector if needed
			return nav && (el === nav || nav.contains(el));
		}

		const touchstartHandler = (e) => {
			if (!isNavOrDescendant(e.target)) return;
			touchstartY = e.touches[0].clientY;
		};

		const touchmoveHandler = (e) => {
			if (!isNavOrDescendant(e.target)) return;
			const touchY = e.touches[0].clientY;
			const touchDiff = touchY - touchstartY;
			if (touchDiff > 50 && window.scrollY === 0) {
				showRefresh = true;
				e.preventDefault();
			}
		};

		const touchendHandler = (e) => {
			if (!isNavOrDescendant(e.target)) return;
			if (showRefresh) {
				showRefresh = false;
				location.reload();
			}
		};

		document.addEventListener('touchstart', touchstartHandler);
		document.addEventListener('touchmove', touchmoveHandler, { passive: false });
		document.addEventListener('touchend', touchendHandler);
		mountedCleanups.push(() => {
			document.removeEventListener('touchstart', touchstartHandler);
			document.removeEventListener('touchmove', touchmoveHandler);
			document.removeEventListener('touchend', touchendHandler);
		});

		if (typeof window !== 'undefined') {
			if (window.applyTheme) {
				window.applyTheme();
			}
		}

		if (window?.electronAPI) {
			const info = await window.electronAPI.send({
				type: 'app:info'
			});
			if (startupController.signal.aborted) return;

			if (info) {
				isApp.set(true);
				appInfo.set(info);

				const data = await window.electronAPI.send({
					type: 'app:data'
				});
				if (startupController.signal.aborted) return;

				if (data) {
					appData.set(data);
				}
			}
		}

		// Listen for messages on the BroadcastChannel
		bc.onmessage = (event) => {
			if (event.data === 'active') {
				isLastActiveTab.set(false); // Another tab became active
			}
		};

		// Set yourself as the last active tab when this tab is focused
		const handleVisibilityChange = () => {
			if (document.visibilityState === 'visible') {
				isLastActiveTab.set(true); // This tab is now the active tab
				bc.postMessage('active'); // Notify other tabs that this tab is active

				// Check token expiry when the tab becomes active
				checkTokenExpiry();
				reconcileChatStates();
			}
		};

		// Add event listener for visibility state changes
		document.addEventListener('visibilitychange', handleVisibilityChange);
		mountedCleanups.push(() => document.removeEventListener('visibilitychange', handleVisibilityChange));

		// Call visibility change handler initially to set state on load
		handleVisibilityChange();

		theme.set(localStorage.theme);

		mobile.set(window.innerWidth < BREAKPOINT);

		const onResize = () => {
			if (window.innerWidth < BREAKPOINT) {
				mobile.set(true);
			} else {
				mobile.set(false);
			}
		};
		window.addEventListener('resize', onResize);
		mountedCleanups.push(() => window.removeEventListener('resize', onResize));

		mountedCleanups.push(user.subscribe(async (value) => {
			if (startupController.signal.aborted) return;
			if (value) {
				$socket?.off('events', chatEventHandler);

				$socket?.on('events', chatEventHandler);

				const userSettings = await getUserSettings(localStorage.token).catch((error) => {
					console.error('Error reading user settings:', error);
					return null;
				});
				if (startupController.signal.aborted) return;
				if (userSettings) {
					settings.set(userSettings.ui);
				} else {
					const localSettings = JSON.parse(localStorage.getItem('settings') ?? '{}');
					settings.set(sanitizeUserSettings({ ui: localSettings }).ui);
				}
				setTextScale($settings?.textScale ?? 1);

				// Set up the token expiry check
				if (tokenTimer) {
					clearInterval(tokenTimer);
				}
				tokenTimer = setInterval(checkTokenExpiry, 15000);
			} else {
				$socket?.off('events', chatEventHandler);
			}
		}));

		// Start independent authentication now; report its outcome after i18n is ready.
		const readSessionUser = (token) => getSessionUser(token, {
			signal: startupController.signal,
			retryUnavailable: true
		}).then(
			(sessionUser) => ({ sessionUser }),
			(error) => ({ sessionUser: null, error })
		);
		const sessionUserToken = localStorage.token;
		const sessionUserRequest = sessionUserToken ? readSessionUser(sessionUserToken) : null;
		// Settings gate the app shell and a new chat's frame waits for the model
		// catalog; fetch both alongside authentication.
		if (sessionUserToken) void getUserSettings(sessionUserToken).catch(() => null);
		if (sessionUserToken && $page.route.id?.startsWith('/(app)')) void getModels(sessionUserToken).catch(() => null);
		let backendConfig = null;
		try {
			backendConfig = await getBackendConfig();
			console.log('Backend config:', backendConfig);
		} catch (error) {
			console.error('Error loading backend config:', error);
		}
		if (startupController.signal.aborted) return;
		// Initialize i18n even if we didn't get a backend config,
		// so `/error` can show something that's not `undefined`.

		initI18n(localStorage?.locale);
		if (!localStorage.locale) {
			const languages = await getLanguages();
			if (startupController.signal.aborted) return;
			const browserLanguages = navigator.languages
				? navigator.languages
				: [navigator.language || navigator.userLanguage];
			const lang = backendConfig?.default_locale
				? backendConfig.default_locale
				: bestMatchingLanguage(languages, browserLanguages, 'en-US');
			changeLanguage(lang);
			dayjs.locale(lang);
		}

		if (backendConfig) {
			// Save Backend Status to Store
			await config.set(backendConfig);
			await WEBUI_NAME.set(backendConfig.name);

			if ($config) {
				await setupSocket($config.features?.enable_websocket ?? true);
				if (startupController.signal.aborted) return;

				const currentUrl = `${window.location.pathname}${window.location.search}`;
				const encodedUrl = encodeURIComponent(currentUrl);

				if (localStorage.token) {
					// Get Session User Info
					const result = await (localStorage.token === sessionUserToken
						? sessionUserRequest
						: readSessionUser(localStorage.token));
					if (startupController.signal.aborted) return;
					if (result && 'error' in result) toast.error(`${result.error}`);
					const sessionUser = result?.sessionUser ?? null;

					if (sessionUser) {
						await user.set(sessionUser);
						// `/api/config` already returns the authenticated fields when the
						// session cookie was sent on the first request. Only make the
						// second request for deployments where the first response was
						// necessarily public.
						const features = backendConfig.features;
						if (!features || !('enable_folders' in features)) {
							try {
								await config.set(await getBackendConfig());
							} catch (error) {
								console.error('Error refreshing backend config:', error);
							}
						}
					} else if (result?.error instanceof SessionUserRequestError &&
						[401, 403].includes(result.error.status)) {
						localStorage.removeItem('token');
						await goto(`/auth?redirect=${encodedUrl}`);
					} else {
						await goto('/error');
					}
				} else {
					// Don't redirect if we're already on the auth page
					// Needed because we pass in tokens from OAuth logins via URL fragments
					if ($page.url.pathname !== '/auth') {
						await goto(`/auth?redirect=${encodedUrl}`);
					}
				}
			}
		} else {
			// Redirect to /error when Backend Not Detected
			await goto(`/error`);
		}

		await tick();

		if (
			document.documentElement.classList.contains('her') &&
			document.getElementById('progress-bar')
		) {
			loadingProgress.subscribe((value) => {
				const progressBar = document.getElementById('progress-bar');

				if (progressBar) {
					progressBar.style.width = `${value}%`;
				}
			});

			await loadingProgress.set(100);

			document.getElementById('splash-screen')?.remove();

			const audio = new Audio(`/audio/greeting.mp3`);
			const playAudio = () => {
				audio.play();
				document.removeEventListener('click', playAudio);
			};

			document.addEventListener('click', playAudio);

			loaded = true;
		} else {
			document.getElementById('splash-screen')?.remove();
			loaded = true;
		}

	});

	onDestroy(() => {
		startupController.abort();
		for (const cleanup of mountedCleanups.splice(0)) cleanup();
		if (tokenTimer) clearInterval(tokenTimer);
		if (heartbeatInterval) clearInterval(heartbeatInterval);
		bc.close();
		resetChatState();
	});
</script>

<svelte:head>
	<title>{$WEBUI_NAME}</title>
	<link crossorigin="anonymous" rel="icon" href="{WEBUI_BASE_URL}/static/favicon.png" />

	<meta name="apple-mobile-web-app-title" content={$WEBUI_NAME} />
	<meta name="description" content={$WEBUI_NAME} />
	<link
		rel="search"
		type="application/opensearchdescription+xml"
		title={$WEBUI_NAME}
		href="/opensearch.xml"
		crossorigin="use-credentials"
	/>
</svelte:head>

{#if showRefresh}
	<div class=" py-5">
		<Spinner className="size-5" />
	</div>
{/if}

{#if loaded}
	{#if $isApp}
		<div class="flex flex-row h-screen">
			<AppSidebar />

			<div class="w-full flex-1 max-w-[calc(100%-4.5rem)]">
				<slot />
			</div>
		</div>
	{:else}
		<slot />
	{/if}
{/if}

<Toaster
	theme={$theme.includes('dark')
		? 'dark'
		: $theme === 'system'
			? window.matchMedia('(prefers-color-scheme: dark)').matches
				? 'dark'
				: 'light'
			: 'light'}
	richColors
	position="top-right"
	style="top: calc(env(safe-area-inset-top, 0px) + 4rem)"
	closeButton
/>
