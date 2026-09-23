<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { onMount, getContext } from 'svelte';
	import { getLanguages, changeLanguage } from '$lib/i18n';
	import { config, settings, theme, user } from '$lib/stores';
	import { compressImage } from '$lib/utils';
	import { normalizeTextScale, setTextScale } from '$lib/utils/text-scale';
	import { normalizePastedTextLimit } from '$lib/utils/pastedText';
	import Switch from '$lib/components/common/Switch.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import SettingLabel from '$lib/components/common/SettingLabel.svelte';
	import ConversationDefaults from './ConversationDefaults.svelte';
	import Photo from '$lib/components/icons/Photo.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	export let saveSettings: (updated?: Record<string, unknown>) => Promise<boolean>;
	const i18n = getContext('i18n');
	let selectedTheme = 'system';
	let languages: Awaited<ReturnType<typeof getLanguages>> = [];
	let lang = $i18n.language;
	let fileInput: HTMLInputElement;
	$: canEditInterface = $user?.role === 'admin' || ($user?.permissions?.settings?.interface ?? true);

	const displayOptions = [
		{ key: 'highContrastMode', label: 'High Contrast Mode', default: false },
		{ key: 'showChatTitleInTab', label: 'Display chat title in tab', default: true }
	] as const;
	const disclosureOptions = [
		{ key: 'collapseCodeBlocks', label: 'Code blocks', description: undefined, expanded: false },
		{ key: 'expandDetails', label: 'Tool details', description: 'Choose whether tool results start expanded or collapsed.', expanded: true }
	] as const;

	async function backgroundChanged() {
		const file = fileInput.files?.[0];
		fileInput.value = '';
		if (!file) return;
		const reader = new FileReader();
		reader.onload = async () => {
			try {
				const backgroundImageUrl = await compressImage(reader.result as string, 1920, 1920);
				await saveSettings({ backgroundImageUrl });
			} catch { toast.error($i18n.t('Failed to load file content.')); }
		};
		reader.onerror = () => toast.error($i18n.t('Failed to load file content.'));
		reader.readAsDataURL(file);
	}

	onMount(async () => {
		selectedTheme = localStorage.theme ?? 'system';
		languages = await getLanguages();
		if (!$config?.features?.enable_easter_eggs) languages = languages.filter(l => l.code !== 'dg-DG');
	});

	function changeTheme(value: string) {
		theme.set(value);
		localStorage.setItem('theme', value);
		const oled = value === 'oled-dark';
		const dark = oled || value === 'dark' || (value === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
		const root = document.documentElement;
		root.classList.toggle('dark', dark);
		root.classList.toggle('light', !dark);
		root.classList.remove('oled-dark');
		for (const [shade, color] of Object.entries({ 800: '#101010', 850: '#050505', 900: '#000000', 950: '#000000' })) {
			if (oled) root.style.setProperty(`--color-gray-${shade}`, color);
			else root.style.removeProperty(`--color-gray-${shade}`);
		}
		document.querySelector('meta[name="theme-color"]')?.setAttribute('content', oled ? '#000000' : dark ? '#171717' : '#ffffff');
	}
</script>

<div id="tab-general" class="flex h-full min-h-0 flex-col text-sm">
	<input hidden type="file" accept="image/png,image/jpeg,image/webp" bind:this={fileInput} on:change={backgroundChanged} />
	<div class="min-h-0 flex-1 space-y-5 overflow-y-auto overscroll-contain pr-1">
		<ConversationDefaults />
		<section>
			<div class="setting-row">
				<SettingLabel htmlFor="theme-setting" label={$i18n.t('Theme')} />
				<select id="theme-setting" class="bg-transparent py-2 pl-2 pr-7 text-right text-xs" bind:value={selectedTheme} on:change={() => changeTheme(selectedTheme)}>
					<option value="system">{$i18n.t('System')}</option>
					<option value="dark">{$i18n.t('Dark')}</option>
					<option value="oled-dark">{$i18n.t('OLED Dark')}</option>
					<option value="light">{$i18n.t('Light')}</option>
				</select>
			</div>
			<div class="setting-row">
				<SettingLabel htmlFor="language-setting" label={$i18n.t('Language')} />
				<select id="language-setting" class="bg-transparent py-2 pl-2 pr-7 text-right text-xs" bind:value={lang} on:change={() => changeLanguage(lang)}>
					{#each languages as language}<option value={language.code}>{language.title}</option>{/each}
				</select>
			</div>
			{#if canEditInterface}
				<div class="setting-row">
					<SettingLabel id="ui-scale-label" label={$i18n.t('UI Scale')} />
					<SegmentedControl labelledby="ui-scale-label">
						{#each [1, 1.25, 1.5] as scale}
							<button type="button" aria-pressed={normalizeTextScale($settings.textScale) === scale} on:click={() => { setTextScale(scale); void saveSettings({ textScale: scale }); }}>{Math.round(scale * 100)}%</button>
						{/each}
					</SegmentedControl>
				</div>
				<div class="setting-row">
					<SettingLabel id="enter-key-behavior-label" label={$i18n.t('Send message')} description={$i18n.t('Choose the key that sends a message. Shift+Enter always starts a new line.')} />
					<SegmentedControl labelledby="enter-key-behavior-label">
						{#each [false, true] as control}
							<button type="button" aria-pressed={($settings.ctrlEnterToSend ?? false) === control} on:click={() => saveSettings({ ctrlEnterToSend: control })}>{control ? 'Ctrl+Enter' : 'Enter'}</button>
						{/each}
					</SegmentedControl>
				</div>
				{#each displayOptions as option}
					<div class="setting-row">
						<SettingLabel id={option.key} label={$i18n.t(option.label)} />
						<Switch state={$settings[option.key] ?? option.default} ariaLabelledbyId={option.key} on:change={event => saveSettings({ [option.key]: event.detail })} />
					</div>
				{/each}
				<div class="setting-row">
					<SettingLabel id="busy-send-label" label={$i18n.t('Send while running')} />
					<SegmentedControl labelledby="busy-send-label">
						{#each ['queue', 'steer'] as behavior}
							<button type="button" aria-pressed={($settings.busyEnterBehavior ?? 'queue') === behavior}
								on:click={() => saveSettings({ busyEnterBehavior: behavior })}>{$i18n.t(behavior === 'queue' ? 'Queue message' : 'Steer conversation')}</button>
						{/each}
					</SegmentedControl>
				</div>
				<div class="setting-row">
					<SettingLabel id="large-text-file-label" label={$i18n.t('Paste Large Text as File')} />
					<Switch state={$settings.largeTextAsFile ?? true} ariaLabelledbyId="large-text-file-label" on:change={event => saveSettings({ largeTextAsFile: event.detail })} />
				</div>
				{#if $settings.largeTextAsFile ?? true}
					<div class="setting-row">
						<SettingLabel htmlFor="pasted-text-limit" label={$i18n.t('Character threshold')} description={$i18n.t('Pastes longer than this many characters become text files.')} />
						<input id="pasted-text-limit" type="number" min="1" max="1000000" step="1" inputmode="numeric"
							class="w-24 rounded-lg bg-gray-50 px-2 py-1.5 text-right text-xs dark:bg-gray-850"
							value={normalizePastedTextLimit($settings.pastedTextCharacterLimit)}
							on:change={event => {
								const value = normalizePastedTextLimit(event.currentTarget.valueAsNumber);
								event.currentTarget.value = String(value);
								void saveSettings({ pastedTextCharacterLimit: value });
							}} />
					</div>
				{/if}
				<div class="setting-row">
					<SettingLabel id="transcript-view-label" label={$i18n.t('Conversation display')} description={$i18n.t('Control the process details shown for completed turns.')} />
					<SegmentedControl labelledby="transcript-view-label">
						{#each ['normal', 'compact'] as mode}
							<button type="button" aria-pressed={($settings.transcriptView ?? 'normal') === mode}
								on:click={() => saveSettings({ transcriptView: mode })}>{$i18n.t(mode === 'normal' ? 'Normal' : 'Compact')}</button>
						{/each}
					</SegmentedControl>
				</div>
				<div class="setting-row">
					<SettingLabel label={$i18n.t('Background Image')} />
					<div class="flex items-center gap-2">
						{#if $settings.backgroundImageUrl}
							<img src={$settings.backgroundImageUrl} alt="" class="h-8 w-12 rounded object-cover" />
							<IconButton label={$i18n.t('Reset')} on:click={() => saveSettings({ backgroundImageUrl: null })}><XMark className="size-4" /></IconButton>
						{/if}
						<IconButton label={$i18n.t('Upload image')} on:click={() => fileInput.click()}><Photo className="size-4" /></IconButton>
					</div>
				</div>
			{/if}
		</section>
		{#if canEditInterface}
			<section>
				<h2 class="mb-2 font-medium">{$i18n.t('Message display')}</h2>
				<div class="setting-row">
					<SettingLabel id="wrapCodeBlocks" label={$i18n.t('Code wrapping')} />
					<Switch state={$settings.wrapCodeBlocks ?? false} ariaLabelledbyId="wrapCodeBlocks" on:change={event => saveSettings({ wrapCodeBlocks: event.detail })} />
				</div>
				{#each disclosureOptions as option}
					<div class="setting-row">
						<SettingLabel id={option.key} label={$i18n.t(option.label)} description={option.description ? $i18n.t(option.description) : undefined} />
						<SegmentedControl labelledby={option.key}>
							{#each [true, false] as expanded}
								{@const value = expanded === option.expanded}
								<button type="button" aria-pressed={($settings[option.key] ?? false) === value} on:click={() => saveSettings({ [option.key]: value })}>{$i18n.t(expanded ? 'Expanded' : 'Collapsed')}</button>
							{/each}
						</SegmentedControl>
					</div>
				{/each}
				<div class="setting-row">
					<SettingLabel id="renderMarkdownInPreviews" label={$i18n.t('Render Markdown in Previews')} />
					<Switch state={$settings.renderMarkdownInPreviews ?? true} ariaLabelledbyId="renderMarkdownInPreviews" on:change={event => saveSettings({ renderMarkdownInPreviews: event.detail })} />
				</div>
			</section>
		{/if}
		<section>
			<h2 class="mb-2 font-medium">{$i18n.t('Notifications')}</h2>
			<div class="setting-row">
				<SettingLabel id="conversation-notifications" label={$i18n.t('Conversation notifications')} />
				<Switch state={$settings.chatNotifications ?? true} ariaLabelledbyId="conversation-notifications" on:change={event => saveSettings({ chatNotifications: event.detail })} />
			</div>
		</section>
	</div>
</div>

<style>
	.setting-row { display: flex; align-items: center; justify-content: space-between; gap: 1rem; min-height: 2.5rem; font-size: 0.8125rem; }
	@media (max-width: 480px) { .setting-row { flex-wrap: wrap; gap: 0.5rem; padding-block: 0.375rem; } }
</style>
