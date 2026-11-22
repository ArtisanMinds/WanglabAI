<script lang="ts">
	import { onMount, getContext } from 'svelte';
	import { openDB, deleteDB } from 'idb';
	import fileSaver from 'file-saver';
	const { saveAs } = fileSaver;

	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import { toast } from 'svelte-sonner';

	import { claimMyLowBalanceNotice } from '$lib/apis/subscriptions';
	import { getModels } from '$lib/apis';
	import { getBanners, markBannersLoaded, resetBannersLoaded } from '$lib/apis/configs';
	import { getUserSettings, sanitizeUserSettings } from '$lib/apis/users';

	import {
		config,
		chatId,
		user,
		settings,
		models,
		modelCatalogStatus,
		banners,
		showSettings,
		showShortcuts,
		showChangelog,
		showSearch,
		showSkillMarket,
		showSidebar,
		showControls,
		mobile
	} from '$lib/stores';

	import Sidebar from '$lib/components/layout/Sidebar.svelte';
	import AccountPending from '$lib/components/layout/Overlay/AccountPending.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Chat from '$lib/components/chat/Chat.svelte';
	import { Shortcut, matchShortcut } from '$lib/shortcuts';
	import { queueChatAction } from '$lib/utils/chatActions';
	import { loadSkillMarket } from '$lib/utils/load-skill-market';

	const i18n = getContext('i18n');

	let loaded = false;
	let handledSettingsUrl = '';
	let DB = null;
	let localDBChats = [];
	let loadingOverlays = 0;

	async function loadOverlay<T>(load: () => Promise<T>, close: () => void): Promise<T | null> {
		loadingOverlays += 1;
		try {
			return await load();
		} catch (error) {
			console.error('Failed to load overlay:', error);
			close();
			toast.error($i18n.t('Failed to load page'), {
				action: { label: $i18n.t('Refresh'), onClick: () => location.reload() }
			});
			return null;
		} finally {
			loadingOverlays -= 1;
		}
	}

	let settingsModule: Promise<typeof import('$lib/components/chat/SettingsModal.svelte') | null> | null = null;
	const loadSettings = () => settingsModule ??= loadOverlay(
		() => import('$lib/components/chat/SettingsModal.svelte'),
		() => { settingsModule = null; showSettings.set(false); }
	);

	const clearChatInputStorage = () => {
		const chatInputKeys = Object.keys(localStorage).filter((key) => key.startsWith('chat-input'));
		if (chatInputKeys.length > 0) {
			chatInputKeys.forEach((key) => {
				localStorage.removeItem(key);
			});
		}
	};

	const checkLocalDBChats = async () => {
		try {
			// Check if IndexedDB exists
			DB = await openDB('Chats', 1);

			if (!DB) {
				return;
			}

			const chats = await DB.getAllFromIndex('chats', 'timestamp');
			localDBChats = chats.map((item, idx) => chats[chats.length - 1 - idx]);

			if (localDBChats.length === 0) {
				DB.close();
				await deleteDB('Chats');
			}
		} catch (error) {
			// IndexedDB Not Found
		}
	};

	const setUserSettings = async () => {
		let userSettings = await getUserSettings(localStorage.token).catch((error) => {
			console.error(error);
			return null;
		});

		if (!userSettings) {
			try {
				userSettings = JSON.parse(localStorage.getItem('settings') ?? '{}');
			} catch (e: unknown) {
				console.error('Failed to parse settings from localStorage', e);
				userSettings = {};
			}
		}
		userSettings = sanitizeUserSettings(userSettings);

		if (userSettings?.ui) {
			settings.set(userSettings.ui);
		}
	};

	const setModels = async () => {
		modelCatalogStatus.set('loading');
		try {
			models.set(await getModels(localStorage.token));
			modelCatalogStatus.set('ready');
		} catch (error) {
			modelCatalogStatus.set([401, 403].includes(error?.status) ? 'unauthorized' : 'error');
			throw error;
		}
	};

	const setBanners = async () => {
		resetBannersLoaded();
		const token = localStorage.token;
		const bannersData = await getBanners(token);
		if (localStorage.token !== token) return;
		banners.set(bannersData);
		markBannersLoaded(token);
	};

	const openSettingsFromUrl = async () => {
		const requestedSettings = $page.url.searchParams.get('settings');
		if (!requestedSettings) {
			handledSettingsUrl = '';
			return;
		}

		const urlKey = `${$page.url.pathname}${$page.url.search}${$page.url.hash}`;
		if (handledSettingsUrl === urlKey) {
			return;
		}
		handledSettingsUrl = urlKey;

		const params = new URLSearchParams($page.url.searchParams);
		params.delete('settings');
		const query = params.toString();
		let path = $page.url.pathname;
		if (requestedSettings.startsWith('admin:') && $user?.role === 'admin') {
			const tab = requestedSettings.slice('admin:'.length);
			path = `/admin/settings/${['general', 'credit', 'connections', 'models', 'db'].includes(tab) ? tab : 'general'}`;
			showSettings.set(false);
		} else {
			showSettings.set(requestedSettings.startsWith('admin:') ? 'general' : requestedSettings);
		}
		await goto(`${path}${query ? `?${query}` : ''}${$page.url.hash}`, {
			replaceState: true,
			noScroll: true,
			keepFocus: true
		});
	};

	onMount(() => {
		if ($user === undefined || $user === null) {
			void goto('/auth');
			return;
		}
		if (!['user', 'admin'].includes($user?.role)) {
			return;
		}

		clearChatInputStorage();
		void checkLocalDBChats();
		void setBanners().catch((e) => console.error('Failed to load banners:', e));
		void setModels().catch((e) => console.error('Failed to load models:', e));

		// Persist showControls: track open/close state separately from saved size
		// chatControlsSize always retains the last width for openPane()
		showControls.set(!$mobile ? localStorage.showControls === 'true' : false);
		const unsubscribeControls = showControls.subscribe((value) => {
			localStorage.showControls = value ? 'true' : 'false';
		});

		let disposed = false;
		let nextNoticeCheck = 0;
		const checkAllowance = async () => {
			if (!$i18n.isInitialized || document.hidden || Date.now() < nextNoticeCheck) return;
			nextNoticeCheck = Date.now() + 120_000;
			const token = localStorage.token;
			try {
				if (await claimMyLowBalanceNotice(token) && !disposed && localStorage.token === token) {
					toast.warning($i18n.t('Less than 10% of your allowance remains for this period.'), {
						duration: 12000,
						action: { label: $i18n.t('Subscription'), onClick: () => showSettings.set('credit') }
					});
				}
			} catch (error) { console.error('Failed to check subscription allowance:', error); }
		};
		$i18n.on('initialized', checkAllowance);
		void checkAllowance();
		const noticeTimer = setInterval(checkAllowance, 120_000);
		document.addEventListener('visibilitychange', checkAllowance);
		void setUserSettings()
			.catch((e) => console.error('Failed to load user settings:', e))
			.then(() => {
				if (disposed) return;
				if ($settings?.version !== $config.version) showChangelog.set(true);
				loaded = true;
			});
		return () => {
			disposed = true;
			$i18n.off('initialized', checkAllowance);
			clearInterval(noticeTimer);
			document.removeEventListener('visibilitychange', checkAllowance);
			unsubscribeControls();
			DB?.close();
		};
	});

	onMount(() => {
		const keydown = (event: KeyboardEvent) => {
			const shortcut = matchShortcut(event);
			if (!shortcut) return;
			const frame = document.querySelector<HTMLIFrameElement>('iframe[data-dsh-conversation]');
			const conversation = frame?.contentDocument;
			switch (shortcut) {
				case Shortcut.NEW_CHAT:
					window.dispatchEvent(new CustomEvent('wangh:new-chat', { cancelable: true }));
					break;
				case Shortcut.DELETE_CHAT:
					if ($chatId) queueChatAction($chatId, 'delete', $i18n.t.bind($i18n));
					break;
				case Shortcut.SEARCH: showSearch.set(!$showSearch); break;
				case Shortcut.OPEN_SETTINGS: showSettings.set(!$showSettings); break;
				case Shortcut.SHOW_SHORTCUTS: showShortcuts.set(!$showShortcuts); break;
				case Shortcut.TOGGLE_SIDEBAR: showSidebar.set(!$showSidebar); break;
				case Shortcut.CLOSE_MODAL:
					if (!$showSettings && !$showShortcuts && !$showSearch) return;
					showSettings.set(false);
					showShortcuts.set(false);
					showSearch.set(false);
					break;
				case Shortcut.FOCUS_INPUT:
					conversation?.querySelector<HTMLTextAreaElement>('[data-composer-card] textarea:not(:disabled)')?.focus();
					break;
				case Shortcut.OPEN_MODEL_SELECTOR:
					conversation?.querySelector<HTMLButtonElement>('[data-model-selector]')?.click();
					break;
				case Shortcut.COPY_LAST_RESPONSE:
					Array.from(conversation?.querySelectorAll<HTMLButtonElement>('[data-turn-tail] [data-copy-message]') ?? []).at(-1)?.click();
					break;
				case Shortcut.COPY_LAST_CODE_BLOCK:
					Array.from(conversation?.querySelectorAll<HTMLButtonElement>('[data-copy-code]') ?? []).at(-1)?.click();
					break;
			}
			event.preventDefault();
		};
		document.addEventListener('keydown', keydown);
		return () => document.removeEventListener('keydown', keydown);
	});

	$: if (loaded && $page.url) {
		void openSettingsFromUrl();
	}

	$: chatRoute = $page.url.pathname === '/' || /^\/c\/[^/]+$/.test($page.url.pathname);
</script>

{#if $showSettings}
	{#await loadSettings() then module}
		{#if module}<svelte:component this={module.default} bind:show={$showSettings} />{/if}
	{/await}
{/if}
{#if $showShortcuts}
	{#await loadOverlay(() => import('$lib/components/chat/ShortcutsModal.svelte'), () => showShortcuts.set(false)) then module}
		{#if module}<svelte:component this={module.default} bind:show={$showShortcuts} />{/if}
	{/await}
{/if}
{#if $showChangelog}
	{#await loadOverlay(() => import('$lib/components/ChangelogModal.svelte'), () => showChangelog.set(false)) then module}
		{#if module}<svelte:component this={module.default} bind:show={$showChangelog} />{/if}
	{/await}
{/if}
{#if $showSkillMarket}
	{#await loadOverlay(loadSkillMarket, () => showSkillMarket.set(false)) then module}
		{#if module}<svelte:component this={module.default} bind:show={$showSkillMarket} />{/if}
	{/await}
{/if}
{#if loadingOverlays > 0 && ($showSettings || $showShortcuts || $showChangelog || $showSkillMarket)}
	<div class="fixed inset-0 z-50 flex items-center justify-center bg-black/20" role="status" aria-label={$i18n.t('Loading...')}>
		<Spinner className="size-5" />
	</div>
{/if}

{#if $user}
	<div class="app relative">
		<div
			class=" text-gray-700 dark:text-gray-100 bg-white dark:bg-gray-900 h-screen max-h-[100dvh] overflow-auto flex flex-row justify-end"
		>
			{#if !['user', 'admin'].includes($user?.role)}
				<AccountPending />
			{:else}
				{#if localDBChats.length > 0}
					<div class="fixed w-full h-full flex z-50">
						<div
							class="absolute w-full h-full backdrop-blur-md bg-white/20 dark:bg-gray-900/50 flex justify-center"
						>
							<div class="m-auto pb-44 flex flex-col justify-center">
								<div class="max-w-md">
									<div class="text-center dark:text-white text-2xl font-medium z-50">
										{$i18n.t('Important Update')}<br />
										{$i18n.t('Action Required for Chat Log Storage')}
									</div>

									<div class=" mt-4 text-center text-sm dark:text-gray-200 w-full">
										{$i18n.t(
											"Saving chat logs directly to your browser's storage is no longer supported. Please take a moment to download and delete your chat logs by clicking the button below. Don't worry, you can easily re-import your chat logs to the backend through"
										)}
										<span class="font-medium dark:text-white"
											>{$i18n.t('Settings')} > {$i18n.t('Chats')} > {$i18n.t('Import Chats')}</span
										>. {$i18n.t(
											'This ensures that your valuable conversations are securely saved to your backend database. Thank you!'
										)}
									</div>

									<div class=" mt-6 mx-auto relative group w-fit">
										<button
											class="relative z-20 flex px-5 py-2 rounded-full bg-white border border-gray-100 dark:border-none hover:bg-gray-100 transition font-medium text-sm"
											on:click={async () => {
												let blob = new Blob([JSON.stringify(localDBChats)], {
													type: 'application/json'
												});
												saveAs(blob, `chat-export-${Date.now()}.json`);

												const tx = DB.transaction('chats', 'readwrite');
												await Promise.all([tx.store.clear(), tx.done]);
												DB.close();
												await deleteDB('Chats');

												localDBChats = [];
											}}
										>
											{$i18n.t('Download & Delete')}
										</button>

										<button
											class="text-xs text-center w-full mt-2 text-gray-400 underline"
											on:click={async () => {
												localDBChats = [];
											}}>{$i18n.t('Close')}</button
										>
									</div>
								</div>
							</div>
						</div>
					</div>
				{/if}

				<Sidebar {chatRoute} />

				{#if loaded}
					{#if chatRoute}
						<Chat chatIdProp={$page.params.id ?? ''} />
					{/if}
					<slot />
				{:else}
					<div
						class="w-full flex-1 h-full flex items-center justify-center {$showSidebar
							? '  md:max-w-[calc(100%-var(--sidebar-width))]'
							: ' '}"
					>
						<Spinner className="size-5" />
					</div>
				{/if}
			{/if}
		</div>
	</div>
{/if}
