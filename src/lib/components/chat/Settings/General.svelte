<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { createEventDispatcher, onMount, getContext } from 'svelte';
	import { getLanguages, changeLanguage } from '$lib/i18n';
	import { config, settings, theme, user } from '$lib/stores';
	import { compressImage } from '$lib/utils';
	import { normalizeTextScale, setTextScale } from '$lib/utils/text-scale';
	import Switch from '$lib/components/common/Switch.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import Photo from '$lib/components/icons/Photo.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	export let saveSettings: (updated?: Record<string, unknown>) => Promise<boolean>;
	const dispatch = createEventDispatcher();
	const i18n = getContext('i18n');
	let selectedTheme = 'system';
	let languages: Awaited<ReturnType<typeof getLanguages>> = [];
	let lang = $i18n.language;
	let fileInput: HTMLInputElement;
	let saving = false;
	$: canEditInterface = $user?.role === 'admin' || ($user?.permissions?.settings?.interface ?? true);

	const displayOptions = [
		{ key: 'highContrastMode', label: 'High Contrast Mode', default: false },
		{ key: 'showChatTitleInTab', label: 'Display chat title in tab', default: true }
	] as const;
	const disclosureOptions = [
		{ key: 'collapseCodeBlocks', label: 'Code blocks', expanded: false },
		{ key: 'expandDetails', label: 'Tool details', expanded: true }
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

	async function save() {
		saving = true;
		if (await saveSettings()) dispatch('save');
		saving = false;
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

<form id="tab-general" class="flex h-full min-h-0 flex-col text-sm" on:submit|preventDefault={save}>
	<input hidden type="file" accept="image/png,image/jpeg,image/webp" bind:this={fileInput} on:change={backgroundChanged} />
	<div class="min-h-0 flex-1 space-y-5 overflow-y-auto overscroll-contain pr-1">
		<section>
			<div class="setting-row">
				<label for="theme-setting">{$i18n.t('Theme')}</label>
				<select id="theme-setting" class="bg-transparent py-2 pl-2 pr-7 text-right text-xs" bind:value={selectedTheme} on:change={() => changeTheme(selectedTheme)}>
					<option value="system">{$i18n.t('System')}</option>
					<option value="dark">{$i18n.t('Dark')}</option>
					<option value="oled-dark">{$i18n.t('OLED Dark')}</option>
					<option value="light">{$i18n.t('Light')}</option>
				</select>
			</div>
			<div class="setting-row">
				<label for="language-setting">{$i18n.t('Language')}</label>
				<select id="language-setting" class="bg-transparent py-2 pl-2 pr-7 text-right text-xs" bind:value={lang} on:change={() => changeLanguage(lang)}>
					{#each languages as language}<option value={language.code}>{language.title}</option>{/each}
				</select>
			</div>
			{#if canEditInterface}
				<div class="setting-row">
					<span id="ui-scale-label">{$i18n.t('UI Scale')}</span>
					<div class="segmented" role="group" aria-labelledby="ui-scale-label">
						{#each [1, 1.25, 1.5] as scale}
							<button type="button" aria-pressed={normalizeTextScale($settings.textScale) === scale} on:click={() => { setTextScale(scale); void saveSettings({ textScale: scale }); }}>{Math.round(scale * 100)}%</button>
						{/each}
					</div>
				</div>
				<div class="setting-row">
					<span id="enter-key-behavior-label">{$i18n.t('Send message')}</span>
					<div class="segmented" role="group" aria-labelledby="enter-key-behavior-label">
						{#each [false, true] as control}
							<button type="button" aria-pressed={($settings.ctrlEnterToSend ?? false) === control} on:click={() => saveSettings({ ctrlEnterToSend: control })}>{control ? 'Ctrl+Enter' : 'Enter'}</button>
						{/each}
					</div>
				</div>
				{#each displayOptions as option}
					<div class="setting-row">
						<span id={option.key}>{$i18n.t(option.label)}</span>
						<Switch state={$settings[option.key] ?? option.default} ariaLabelledbyId={option.key} on:change={event => saveSettings({ [option.key]: event.detail })} />
					</div>
				{/each}
				<div class="setting-row">
					<span>{$i18n.t('Chat Background Image')}</span>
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
					<span id="wrapCodeBlocks">{$i18n.t('Code wrapping')}</span>
					<Switch state={$settings.wrapCodeBlocks ?? false} ariaLabelledbyId="wrapCodeBlocks" on:change={event => saveSettings({ wrapCodeBlocks: event.detail })} />
				</div>
				{#each disclosureOptions as option}
					<div class="setting-row">
						<span id={option.key}>{$i18n.t(option.label)}</span>
						<div class="segmented" role="group" aria-labelledby={option.key}>
							{#each [true, false] as expanded}
								{@const value = expanded === option.expanded}
								<button type="button" aria-pressed={($settings[option.key] ?? false) === value} on:click={() => saveSettings({ [option.key]: value })}>{$i18n.t(expanded ? 'Expanded' : 'Collapsed')}</button>
							{/each}
						</div>
					</div>
				{/each}
				<div class="setting-row">
					<span id="renderMarkdownInPreviews">{$i18n.t('Render Markdown in Previews')}</span>
					<Switch state={$settings.renderMarkdownInPreviews ?? true} ariaLabelledbyId="renderMarkdownInPreviews" on:change={event => saveSettings({ renderMarkdownInPreviews: event.detail })} />
				</div>
			</section>
		{/if}
		<section>
			<h2 class="mb-2 font-medium">{$i18n.t('Notifications')}</h2>
			<div class="setting-row">
				<span id="conversation-notifications">{$i18n.t('Conversation notifications')}</span>
				<Switch state={$settings.chatNotifications ?? true} ariaLabelledbyId="conversation-notifications" on:change={event => saveSettings({ chatNotifications: event.detail })} />
			</div>
		</section>
	</div>
	<div class="flex justify-end pt-4">
		<button type="submit" disabled={saving} class="rounded-full bg-black px-4 py-1.5 font-medium text-white hover:bg-gray-800 disabled:opacity-50 dark:bg-white dark:text-black dark:hover:bg-gray-200">{$i18n.t('Save')}</button>
	</div>
</form>

<style>
	.setting-row { display: flex; align-items: center; justify-content: space-between; gap: 1rem; min-height: 2.5rem; font-size: 0.8125rem; }
	.setting-row > span { min-width: 0; }
	.segmented { display: inline-flex; flex-shrink: 0; padding: 3px; border-radius: 7px; background: #f3f4f6; }
	.segmented button { padding: 4px 10px; border-radius: 5px; font-size: 0.75rem; white-space: nowrap; color: #6b7280; }
	.segmented button[aria-pressed='true'] { background: #fff; color: #111827; box-shadow: 0 1px 3px #00000014; }
	:global(.dark) .segmented { background: #262626; }
	:global(.dark) .segmented button { color: #a3a3a3; }
	:global(.dark) .segmented button[aria-pressed='true'] { background: #404040; color: #f5f5f5; }
</style>
