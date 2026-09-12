<script lang="ts">
	import { getContext } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { settings } from '$lib/stores';
	import type { SettingsModalRequest } from '$lib/stores';
	import { updateUserSettings } from '$lib/apis/users';

	import Modal from '../common/Modal.svelte';
	import About from './Settings/About.svelte';
	import Credit from './Settings/Credit.svelte';
	import General from './Settings/General.svelte';
	import Account from './Settings/Account.svelte';
	import PersonalModels from './Settings/PersonalModels.svelte';
	import Cube from '../icons/Cube.svelte';
	import DataControls from './Settings/DataControls.svelte';
	import Search from '../icons/Search.svelte';
	import XMark from '../icons/XMark.svelte';
	import DatabaseSettings from '../icons/DatabaseSettings.svelte';
	import SettingsAlt from '../icons/SettingsAlt.svelte';
	import UserCircle from '../icons/UserCircle.svelte';
	import InfoCircle from '../icons/InfoCircle.svelte';

	const i18n = getContext('i18n');

	export let show: boolean | string | SettingsModalRequest = false;
	let modalShow = false;
	let lastShow: boolean | string | SettingsModalRequest = false;

	$: if (show !== lastShow) {
		lastShow = show;
		if (show && typeof show === 'object') {
			selectedTab = show.tab;
			show = true;
			lastShow = true;
			modalShow = true;
		} else if (typeof show === 'string') {
			selectedTab = show;
			show = true;
			lastShow = true;
			modalShow = true;
		} else {
			modalShow = show;
			if (!show) {
				selectedTab = 'general';
			}
		}
	}

	$: if (!modalShow && show !== false) {
		show = false;
		lastShow = false;
		selectedTab = 'general';
	}

	interface SettingsTab {
		id: string;
		title: string;
		keywords: string[];
	}

	const allSettings: SettingsTab[] = [
		{ id: 'general', title: 'General', keywords: ['Theme', 'Language', 'Notifications', 'UI Scale', 'Send message', 'Chat Background Image', 'High Contrast Mode', 'Message display', 'Code wrapping', 'Code blocks', 'Tool details'] },
		{ id: 'models', title: 'Models', keywords: ['Default model', 'Pinned', 'Model order'] },
		{ id: 'account', title: 'Account', keywords: ['Your Account', 'Name', 'Bio', 'API keys', 'Change Password'] },
		{ id: 'data_controls', title: 'Data Controls', keywords: ['Archived Chats', 'Export Chats', 'Import Chats', 'Delete All Chats'] },
		{ id: 'credit', title: 'Subscription', keywords: ['Credit', 'Subscription'] },
		{ id: 'about', title: 'About', keywords: ['Version', 'Documentation', 'License'] }
	];
	const tabIcons = { general: SettingsAlt, models: Cube, account: UserCircle, data_controls: DatabaseSettings, credit: UserCircle, about: InfoCircle };

	let availableSettings: SettingsTab[] = [];
	let filteredSettings: string[] = [];

	let search = '';

	$: availableSettings = allSettings;
	$: {
		const query = search.trim().toLocaleLowerCase();
		filteredSettings = availableSettings
			.filter((tab) =>
				[tab.title, ...tab.keywords].some(
					(label) =>
						label.toLocaleLowerCase().includes(query) ||
						$i18n.t(label).toLocaleLowerCase().includes(query)
				)
			)
			.map((tab) => tab.id);
	}
	$: {
		if (!availableSettings.some((tab) => tab.id === selectedTab)) {
			selectedTab = 'general';
		} else if (filteredSettings.length > 0 && !filteredSettings.includes(selectedTab)) {
			selectedTab = filteredSettings[0];
		}
	}

	let settingsSave = Promise.resolve(true);
	let pendingSettingsSaves = 0;
	let savedSettings = $settings;
	const saveSettings = (updated: Record<string, unknown> = {}) => {
		if (pendingSettingsSaves === 0) savedSettings = $settings;
		pendingSettingsSaves += 1;
		const ui = { ...$settings, ...updated };
		const token = localStorage.token;
		settings.set(ui);
		settingsSave = settingsSave.then(async () => {
			try {
				const result = await updateUserSettings(token, { ui });
				if (!result) throw new Error('Settings update failed');
				savedSettings = ui;
				return true;
			} catch {
				if ($settings === ui) settings.set(savedSettings);
				toast.error($i18n.t('Failed to update settings'));
				return false;
			} finally {
				pendingSettingsSaves -= 1;
			}
		});
		return settingsSave;
	};

	let selectedTab = 'general';

	const scrollHandler = (event: WheelEvent) => {
		const container = event.currentTarget as HTMLElement;
		if (!event.ctrlKey && container.scrollWidth > container.clientWidth) {
			event.preventDefault();
			container.scrollLeft += event.deltaY;
		}
	};
</script>

<Modal size="2xl" bind:show={modalShow}>
	<div class="settings-modal text-gray-700 dark:text-gray-100 mx-1">
		<div class=" flex justify-between dark:text-gray-300 px-4 md:px-4.5 pt-4.5 pb-0.5 md:pb-2.5">
			<div class=" text-lg font-medium self-center">{$i18n.t('Settings')}</div>
			<button
				aria-label={$i18n.t('Close settings modal')}
				class="self-center"
				on:click={() => {
					show = false;
				}}
			>
				<XMark className="w-5 h-5"></XMark>
			</button>
		</div>

		<div class="flex flex-col md:flex-row w-full pt-1 pb-4">
			<div
				role="tablist"
				id="settings-tabs-container"
				on:wheel|nonpassive={scrollHandler}
				class="tabs flex flex-row overflow-x-auto gap-2.5 mx-3 md:pr-4 md:gap-1 md:flex-col flex-1 md:flex-none md:w-50 md:min-h-[42rem] md:max-h-[42rem] md:overflow-x-hidden md:overflow-y-auto dark:text-gray-200 text-sm text-left mb-1 md:mb-0 -translate-y-1"
			>
				<div
					class="hidden md:flex w-full rounded-full px-2.5 gap-2 bg-gray-100/80 dark:bg-gray-850/80 backdrop-blur-2xl my-1 mb-1.5"
					id="settings-search"
				>
					<div class="self-center rounded-l-xl bg-transparent">
						<Search
							className="size-3.5"
							strokeWidth={($settings?.highContrastMode ?? false) ? '3' : '1.5'}
						/>
					</div>
					<label class="sr-only" for="search-input-settings-modal">{$i18n.t('Search')}</label>
					<input
						class={`w-full py-1 text-sm bg-transparent dark:text-gray-300 outline-hidden
								${($settings?.highContrastMode ?? false) ? 'placeholder-gray-800' : ''}`}
						bind:value={search}
						id="search-input-settings-modal"
						placeholder={$i18n.t('Search')}
					/>
				</div>
				{#each filteredSettings as tabId (tabId)}
					{@const tab = allSettings.find((item) => item.id === tabId)}
					<button type="button" role="tab" aria-controls={`tab-${tabId}`} aria-selected={selectedTab === tabId}
						class="flex min-w-fit items-center gap-2 rounded-lg px-2.5 py-2 text-left transition-colors {selectedTab === tabId ? 'bg-gray-100 text-gray-900 dark:bg-gray-800 dark:text-white' : 'text-gray-600 hover:bg-gray-50 dark:text-gray-300 dark:hover:bg-gray-850'}"
						on:click={() => (selectedTab = tabId)}>
						<svelte:component this={tabIcons[tabId]} className="size-4 shrink-0" />
						<span>{$i18n.t(tab.title)}</span>
					</button>
				{:else}
					<div class="w-full px-2 py-2 text-sm text-gray-500">{$i18n.t('No results found')}</div>
				{/each}
			</div>
			<div
				class="flex-1 min-w-0 px-3.5 md:pl-0 md:pr-4.5 md:min-h-[42rem] max-h-[42rem] overflow-hidden"
			>
				{#if selectedTab === 'models'}
					<PersonalModels {saveSettings} />
				{:else if selectedTab === 'general'}
					<General
						{saveSettings}
						on:save={() => {
							toast.success($i18n.t('Settings saved successfully!'));
						}}
					/>
				{:else if selectedTab === 'account'}
					<Account
						{saveSettings}
						on:save={() => {
							toast.success($i18n.t('Settings saved successfully!'));
						}}
					/>
				{:else if selectedTab === 'data_controls'}
					<DataControls {saveSettings} />
				{:else if selectedTab === 'credit'}
					<Credit />
				{:else if selectedTab === 'about'}
					<About />
				{/if}
			</div>
		</div>
	</div>
</Modal>

<style>
	input::-webkit-outer-spin-button,
	input::-webkit-inner-spin-button {
		/* display: none; <- Crashes Chrome on hover */
		-webkit-appearance: none;
		margin: 0; /* <-- Apparently some margin are still there even though it's hidden */
	}

	.tabs::-webkit-scrollbar {
		display: none; /* for Chrome, Safari and Opera */
	}

	.tabs {
		-ms-overflow-style: none; /* IE and Edge */
		scrollbar-width: none; /* Firefox */
	}

	.settings-modal :global(input[type='number']) {
		appearance: textfield;
		-moz-appearance: textfield; /* Firefox */
	}
</style>
