<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { onMount, getContext } from 'svelte';
	import { getLanguages, changeLanguage } from '$lib/i18n';
	import { config, settings, theme, user } from '$lib/stores';
	import { compressImage } from '$lib/utils';
	import { normalizeTextScale, setTextScale } from '$lib/utils/text-scale';
	import { normalizePastedTextLimit, PASTED_TEXT_LIMIT_OPTIONS } from '$lib/utils/pastedText';
	import { normalizeTranscriptView, TRANSCRIPT_VIEW_MODES } from '$lib/utils/dshSurface';
	import Switch from '$lib/components/common/Switch.svelte';
	import IconButton from '$lib/components/common/IconButton.svelte';
	import SegmentedControl from '$lib/components/common/SegmentedControl.svelte';
	import SettingLabel from '$lib/components/common/SettingLabel.svelte';
	import SettingRow from '$lib/components/common/SettingRow.svelte';
	import ConversationDefaults from './ConversationDefaults.svelte';
	import SubagentModel from './SubagentModel.svelte';
	import ImageToolModel from './ImageToolModel.svelte';
	import Photo from '$lib/components/icons/Photo.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	export let saveSettings: (updated?: Record<string, unknown>) => Promise<boolean>;
	const i18n = getContext('i18n');
	let selectedTheme = 'system';
	let languages: Awaited<ReturnType<typeof getLanguages>> = [];
	let lang = $i18n.language;
	let fileInput: HTMLInputElement;
	let modifierKey = 'Ctrl';
	const imageCompressionSizes = [320, 480, 640] as const;
	$: imageCompressionEnabled = $settings.imageCompression !== false;
	$: canEditInterface =
		$user?.role === 'admin' || ($user?.permissions?.settings?.interface ?? true);

	function normalizeImageCompressionSize(value: unknown) {
		let size = value;
		if (value && typeof value === 'object') {
			const dimensions = value as { width?: unknown; height?: unknown };
			size = dimensions.width === dimensions.height ? dimensions.width : undefined;
		}
		return imageCompressionSizes.find((option) => option === size) ?? 480;
	}

	const displayOptions = [
		{
			key: 'highContrastMode',
			label: 'High Contrast Mode',
			description: undefined,
			default: false
		},
		{
			key: 'showChatTitleInTab',
			label: 'Display chat title in tab',
			description: 'Show the conversation title in the browser tab.',
			default: true
		}
	] as const;
	const TRANSCRIPT_VIEW_LABELS = {
		compact: 'Concise',
		standard: 'Standard',
		detailed: 'Detailed'
	} as const;
	const TRANSCRIPT_VIEW_DESCRIPTIONS = {
		compact:
			'Completed turns fold their process. Running steps show only their names, without commands, paths or reasoning previews.',
		standard:
			'Completed turns fold their process. Running steps show the current command, path or search, and folded reasoning previews its first line.',
		detailed:
			'Like Standard, but the current turn lists every step; only earlier turns group their steps.'
	} as const;
	const disclosureOptions = [
		{ key: 'collapseCodeBlocks', label: 'Code blocks', description: undefined, expanded: false },
		{
			key: 'expandDetails',
			label: 'Tool details',
			description: 'Choose whether tool results start expanded or collapsed.',
			expanded: true
		}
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
			} catch {
				toast.error($i18n.t('Failed to load file content.'));
			}
		};
		reader.onerror = () => toast.error($i18n.t('Failed to load file content.'));
		reader.readAsDataURL(file);
	}

	onMount(async () => {
		modifierKey = /Mac/i.test(navigator.userAgent) ? '⌘' : 'Ctrl';
		selectedTheme = localStorage.theme ?? 'system';
		languages = await getLanguages();
		if (!$config?.features?.enable_easter_eggs)
			languages = languages.filter((l) => l.code !== 'dg-DG');
	});

	function changeTheme(value: string) {
		theme.set(value);
		localStorage.setItem('theme', value);
		const oled = value === 'oled-dark';
		const dark =
			oled ||
			value === 'dark' ||
			(value === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
		const root = document.documentElement;
		root.classList.toggle('dark', dark);
		root.classList.toggle('light', !dark);
		root.classList.remove('oled-dark');
		for (const [shade, color] of Object.entries({
			800: '#101010',
			850: '#050505',
			900: '#000000',
			950: '#000000'
		})) {
			if (oled) root.style.setProperty(`--color-gray-${shade}`, color);
			else root.style.removeProperty(`--color-gray-${shade}`);
		}
		document
			.querySelector('meta[name="theme-color"]')
			?.setAttribute('content', oled ? '#000000' : dark ? '#171717' : '#ffffff');
	}
</script>

<div id="tab-general" class="flex h-full min-h-0 flex-col text-sm">
	<input
		hidden
		type="file"
		accept="image/png,image/jpeg,image/webp"
		bind:this={fileInput}
		on:change={backgroundChanged}
	/>
	<div class="min-h-0 flex-1 space-y-5 overflow-y-auto overscroll-contain pr-1">
		<ConversationDefaults />
		<section class="space-y-0.5">
			<h2 class="mb-2 px-2 font-medium">{$i18n.t('Interface')}</h2>
			<SettingRow hover>
				<SettingLabel id="theme-setting" label={$i18n.t('Theme')} />
				<SegmentedControl labelledby="theme-setting">
					{#each ['system', 'light', 'dark', 'oled-dark'] as themeOption}
						<button type="button" aria-pressed={selectedTheme === themeOption} on:click={() => { selectedTheme = themeOption; changeTheme(themeOption); }}>
							{$i18n.t(themeOption === 'system' ? 'System' : themeOption === 'light' ? 'Light' : themeOption === 'dark' ? 'Dark' : 'OLED Dark')}
						</button>
					{/each}
				</SegmentedControl>
			</SettingRow>
			<SettingRow hover>
				<SettingLabel id="language-setting" label={$i18n.t('Language')} />
				<SegmentedControl labelledby="language-setting">
					{#each languages as language}
						<button type="button" aria-pressed={lang === language.code} on:click={() => { lang = language.code; void changeLanguage(language.code); }}>{language.title}</button>
					{/each}
				</SegmentedControl>
			</SettingRow>
			{#if canEditInterface}
				<SettingRow hover>
					<SettingLabel id="ui-scale-label" label={$i18n.t('UI Scale')} />
					<SegmentedControl labelledby="ui-scale-label">
						{#each [1, 1.25, 1.5] as scale}
							<button
								type="button"
								aria-pressed={normalizeTextScale($settings.textScale) === scale}
								on:click={() => {
									setTextScale(scale);
									void saveSettings({ textScale: scale });
								}}>{Math.round(scale * 100)}%</button
							>
						{/each}
					</SegmentedControl>
				</SettingRow>
				<SettingRow hover>
					<SettingLabel id="conversation-width" label={$i18n.t('Conversation width')} />
					<SegmentedControl labelledby="conversation-width">
						{#each [{ value: 'standard', label: 'Standard' }, { value: 'wide', label: 'Wider' }, { value: 'full', label: 'Full width' }] as option}
							<button type="button" aria-pressed={($settings.chatWidth ?? ($settings.widescreenMode ? 'full' : 'standard')) === option.value}
								on:click={() => saveSettings({ chatWidth: option.value, widescreenMode: option.value === 'full' })}>{$i18n.t(option.label)}</button>
						{/each}
					</SegmentedControl>
				</SettingRow>
				{#each displayOptions as option}
					<SettingRow hover>
						<SettingLabel
							id={option.key}
							label={$i18n.t(option.label)}
							description={option.description ? $i18n.t(option.description) : undefined}
						/>
						<Switch
							state={$settings[option.key] ?? option.default}
							ariaLabelledbyId={option.key}
							on:change={(event) => saveSettings({ [option.key]: event.detail })}
						/>
					</SettingRow>
				{/each}
				<SettingRow hover>
					<SettingLabel label={$i18n.t('Background Image')} />
					<div class="flex items-center gap-2">
						{#if $settings.backgroundImageUrl}
							<img
								src={$settings.backgroundImageUrl}
								alt=""
								class="h-8 w-12 rounded object-cover"
							/>
							<IconButton
								label={$i18n.t('Reset')}
								on:click={() => saveSettings({ backgroundImageUrl: null })}
								><XMark className="size-4" /></IconButton
							>
						{/if}
						<IconButton label={$i18n.t('Upload image')} on:click={() => fileInput.click()}
							><Photo className="size-4" /></IconButton
						>
					</div>
				</SettingRow>
			{/if}
		</section>
		{#if canEditInterface}
			<section class="space-y-0.5">
				<h2 class="mb-2 px-2 font-medium">{$i18n.t('Input')}</h2>
				<SettingRow hover>
					<SettingLabel
						id="enter-key-behavior-label"
						label={$i18n.t('Send message')}
						description={$i18n.t(
							'Choose the key that sends a message. Shift+Enter always starts a new line.'
						)}
					/>
					<SegmentedControl labelledby="enter-key-behavior-label">
						{#each [false, true] as control}
							<button
								type="button"
								aria-pressed={($settings.ctrlEnterToSend ?? false) === control}
								on:click={() => saveSettings({ ctrlEnterToSend: control })}
								>{control ? `${modifierKey}+Enter` : 'Enter'}</button
							>
						{/each}
					</SegmentedControl>
				</SettingRow>
				<SettingRow hover>
					<SettingLabel id="busy-send-label" label={$i18n.t('Send while running')} />
					<SegmentedControl labelledby="busy-send-label">
						{#each ['queue', 'steer'] as behavior}
							<button
								type="button"
								aria-pressed={($settings.busyEnterBehavior ?? 'queue') === behavior}
								on:click={() => saveSettings({ busyEnterBehavior: behavior })}
								>{$i18n.t(behavior === 'queue' ? 'Queue message' : 'Steer conversation')}</button
							>
						{/each}
					</SegmentedControl>
				</SettingRow>
				<SettingRow hover>
					<SettingLabel
						id="large-text-file-label"
						label={$i18n.t('Paste Large Text as File')}
						description={$i18n.t('Pastes longer than this many characters become text files.')}
					/>
					<Switch
						state={$settings.largeTextAsFile ?? true}
						ariaLabelledbyId="large-text-file-label"
						on:change={(event) => saveSettings({ largeTextAsFile: event.detail })}
					/>
				</SettingRow>
				<SettingRow hover>
					<SettingLabel id="pasted-text-limit" label={$i18n.t('Character threshold')} />
					<SegmentedControl labelledby="pasted-text-limit">
						{#each PASTED_TEXT_LIMIT_OPTIONS as limit}
							<button
								type="button"
								disabled={!($settings.largeTextAsFile ?? true)}
								aria-pressed={normalizePastedTextLimit($settings.pastedTextCharacterLimit) === limit}
								on:click={() => saveSettings({ pastedTextCharacterLimit: limit })}
								>{limit}</button
							>
						{/each}
					</SegmentedControl>
				</SettingRow>
			</section>
			<section class="space-y-0.5">
				<h2 class="mb-2 px-2 font-medium">{$i18n.t('Message display')}</h2>
				<SettingRow hover>
					<SettingLabel
						id="transcript-view-label"
						label={$i18n.t('Conversation display')}
						description={$i18n.t(TRANSCRIPT_VIEW_DESCRIPTIONS[normalizeTranscriptView($settings.transcriptView)])}
					/>
					<SegmentedControl labelledby="transcript-view-label">
						{#each TRANSCRIPT_VIEW_MODES as mode}
							<button
								type="button"
								aria-pressed={normalizeTranscriptView($settings.transcriptView) === mode}
								on:click={() => saveSettings({ transcriptView: mode })}
								>{$i18n.t(TRANSCRIPT_VIEW_LABELS[mode])}</button
							>
						{/each}
					</SegmentedControl>
				</SettingRow>
				<SettingRow hover>
					<SettingLabel id="wrapCodeBlocks" label={$i18n.t('Code wrapping')} />
					<Switch
						state={$settings.wrapCodeBlocks ?? false}
						ariaLabelledbyId="wrapCodeBlocks"
						on:change={(event) => saveSettings({ wrapCodeBlocks: event.detail })}
					/>
				</SettingRow>
				<SettingRow hover>
					<SettingLabel id="renderCodeBlocks" label={$i18n.t('Code block previews')}
						description={$i18n.t('Preview LaTeX, Markdown, HTML and SVG. Copy keeps the source.')} />
					<Switch state={$settings.renderCodeBlocks ?? false} ariaLabelledbyId="renderCodeBlocks"
						on:change={(event) => saveSettings({ renderCodeBlocks: event.detail })} />
				</SettingRow>
				{#each disclosureOptions as option}
					<SettingRow hover>
						<SettingLabel
							id={option.key}
							label={$i18n.t(option.label)}
							description={option.description ? $i18n.t(option.description) : undefined}
						/>
						<SegmentedControl labelledby={option.key}>
							{#each [true, false] as expanded}
								{@const value = expanded === option.expanded}
								<button
									type="button"
									aria-pressed={($settings[option.key] ?? false) === value}
									on:click={() => saveSettings({ [option.key]: value })}
									>{$i18n.t(expanded ? 'Expanded' : 'Collapsed')}</button
								>
							{/each}
						</SegmentedControl>
					</SettingRow>
				{/each}
				<SettingRow hover>
					<SettingLabel
						id="renderMarkdownInPreviews"
						label={$i18n.t('Render Markdown in Previews')}
					/>
					<Switch
						state={$settings.renderMarkdownInPreviews ?? true}
						ariaLabelledbyId="renderMarkdownInPreviews"
						on:change={(event) => saveSettings({ renderMarkdownInPreviews: event.detail })}
					/>
				</SettingRow>
			</section>
		{/if}
		<section class="space-y-0.5">
			<h2 class="mb-2 px-2 font-medium">{$i18n.t('Images')}</h2>
			<SettingRow hover>
				<SettingLabel
					id="image-compression-label"
					label={$i18n.t('Image Compression')}
					description={$i18n.t('Compress images read by the model proportionally without enlarging smaller images.')}
				/>
				<Switch
					state={imageCompressionEnabled}
					ariaLabelledbyId="image-compression-label"
					on:change={(event) => saveSettings({ imageCompression: event.detail })}
				/>
			</SettingRow>
			<SettingRow hover>
				<SettingLabel id="image-compression-size" label={$i18n.t('Image Compression Size')} />
				<SegmentedControl labelledby="image-compression-size">
					{#each imageCompressionSizes as size}
						<button
							type="button"
							disabled={!imageCompressionEnabled}
							aria-pressed={normalizeImageCompressionSize($settings.imageCompressionSize) === size}
							on:click={() => saveSettings({ imageCompressionSize: { width: size, height: size } })}
							>{size}</button
						>
					{/each}
				</SegmentedControl>
			</SettingRow>
		</section>
		<section class="space-y-0.5">
			<h2 class="mb-2 px-2 font-medium">{$i18n.t('Notifications')}</h2>
			<SettingRow hover>
				<SettingLabel
					id="conversation-notifications"
					label={$i18n.t('Conversation notifications')}
				/>
				<Switch
					state={$settings.chatNotifications ?? true}
					ariaLabelledbyId="conversation-notifications"
					on:change={(event) => saveSettings({ chatNotifications: event.detail })}
				/>
			</SettingRow>
		</section>
		<!-- Hidden until at least one model row renders (runtime available). -->
		<section class="hidden space-y-0.5 has-[>:nth-child(2)]:block">
			<h2 class="mb-2 px-2 font-medium">{$i18n.t('Agent models')}</h2>
			<SubagentModel />
			<ImageToolModel />
		</section>
	</div>
</div>
