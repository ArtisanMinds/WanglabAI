<script lang="ts">
	import { v4 as uuidv4 } from 'uuid';
	import { getContext, onMount, tick } from 'svelte';
	import { goto } from '$app/navigation';
	import type { i18n as I18n } from 'i18next';
	import type { Writable } from 'svelte/store';
	import { pendingSkillDraft, selectedFolder, user, skillMarketSelection } from '$lib/stores';
	import { MARKET_CATEGORIES, MARKET_SKILLS, createMarketSearch } from '$lib/utils/skill-market';
	import {
		getAgentModes,
		setDefaultModeCapability,
		type BuiltinAgentMode,
		type ModeCapabilityDefaults,
		type OptionalModeCapability
	} from '$lib/apis/agent-modes';
	import Modal from '$lib/components/common/Modal.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Checkbox from '$lib/components/common/Checkbox.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import BookOpen from '$lib/components/icons/BookOpen.svelte';
	import FileTypeIcon from '$lib/components/common/FileTypeIcon.svelte';
	import DocumentCheck from '$lib/components/icons/DocumentCheck.svelte';
	import DocumentChartBar from '$lib/components/icons/DocumentChartBar.svelte';
	import DocumentPage from '$lib/components/icons/DocumentPage.svelte';
	import Computer from '$lib/components/icons/Computer.svelte';
	import ChatBubbleOval from '$lib/components/icons/ChatBubbleOval.svelte';
	import ChartBar from '$lib/components/icons/ChartBar.svelte';
	import Camera from '$lib/components/icons/Camera.svelte';
	import Clapperboard from '$lib/components/icons/Clapperboard.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import ArrowRight from '$lib/components/icons/ArrowRight.svelte';
	import ArrowLeft from '$lib/components/icons/ArrowLeft.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';
	import Share from '$lib/components/icons/Share.svelte';
	import PencilSquare from '$lib/components/icons/PencilSquare.svelte';
	import CommandLine from '$lib/components/icons/CommandLine.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import Database from '$lib/components/icons/Database.svelte';
	import Photo from '$lib/components/icons/Photo.svelte';
	import Users from '$lib/components/icons/Users.svelte';
	import QueueList from '$lib/components/icons/QueueList.svelte';
	import ClockRotateRight from '$lib/components/icons/ClockRotateRight.svelte';
	import Agile from '$lib/components/icons/Agile.svelte';
	import Goal from '$lib/components/icons/Goal.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import Minus from '$lib/components/icons/Minus.svelte';
	import ModelPrices from './ModelPrices.svelte';

	export let show = true;
	const i18n: Writable<I18n> = getContext('i18n');
	const icons = {
		diagram: Share,
		sketch: PencilSquare,
		slides: Computer,
		paper: BookOpen,
		patent: DocumentCheck,
		official: DocumentPage,
		article: ChatBubbleOval,
		charts: ChartBar,
		video: Camera,
		drama: Clapperboard,
		report: DocumentChartBar,
		research: Database
	};
	let tab: 'skills' | 'capabilities' | 'prices' = 'skills';
	let selectedId: string = 'ppt-gen';
	let mobileDetail = false;
	let detailPane: HTMLElement;
	let invoking = '';
	let error = '';
	let query = '';
	let requestId = '';
	let useTimer: ReturnType<typeof setTimeout> | undefined;
	// The composer answers within moments; a missing answer must not leave the market busy.
	const USE_TIMEOUT_MS = 30_000;
	let capabilityDefaults: ModeCapabilityDefaults | null = null;
	let capabilityLoading = false;
	let capabilitySaving = new Set<string>();
	let capabilitySaved = false;
	let capabilityOwner: string | undefined;
	let capabilityError = '';
	let capabilityController: AbortController | undefined;
	const capabilityModes: BuiltinAgentMode[] = ['minimal', 'standard'];

	const capabilities = [
		{ label: 'Workspace files', icon: Folder, chat: 'Built in', work: 'Built in' },
		{ label: 'PDF writing', file: 'document.pdf', chat: 'Built in', work: 'Built in' },
		{ label: 'Word writing', file: 'document.docx', chat: 'Built in', work: 'Built in' },
		{
			label: 'Spreadsheet processing',
			file: 'spreadsheet.xlsx',
			chat: 'Built in',
			work: 'Built in'
		},
		{ label: 'Terminal', icon: CommandLine, chat: 'Built in', work: 'Built in' },
		{
			// One Search switch covers web search and page reading; its saved key stays `fetch`.
			label: 'Web search',
			icon: Search,
			chat: 'Manual',
			work: 'Enabled by default',
			option: 'fetch' as OptionalModeCapability
		},
		{
			label: 'Professional search', icon: Database, chat: 'Manual', work: 'Manual',
			option: 'professional_search' as OptionalModeCapability,
			hint: 'Search academic, financial, company and legal datasets. Charged per request.'
		},
		{
			label: 'Image generation',
			icon: Photo,
			chat: 'Manual',
			work: 'Manual',
			option: 'image' as OptionalModeCapability
		},
		{ label: 'Task list', icon: QueueList, chat: 'Unavailable', work: 'Enabled by default' },
		{
			label: 'Background jobs',
			icon: ClockRotateRight,
			chat: 'Unavailable',
			work: 'Enabled by default'
		},
		{
			label: 'Ask Question',
			icon: ChatBubbleOval,
			chat: 'Unavailable',
			work: 'Enabled by default'
		},
		{
			label: 'Subagents',
			icon: Users,
			chat: 'Unavailable',
			work: 'Manual',
			option: 'subagents' as OptionalModeCapability,
			hint: 'Run model tasks in parallel; costs can add up quickly.'
		},
		{
			label: 'Workflows',
			icon: Agile,
			chat: 'Unavailable',
			work: 'Manual',
			option: 'workflow' as OptionalModeCapability,
			hint: 'Run tasks in steps or loops, with multiple models when needed.'
		},
		{
			label: 'Ongoing goal',
			icon: Goal,
			chat: 'Unavailable',
			work: 'Manual',
			option: 'goal' as OptionalModeCapability
		}
	];

	$: if (capabilityOwner !== $user?.id) {
		capabilityController?.abort();
		capabilityOwner = $user?.id;
		capabilityDefaults = null;
		capabilityLoading = false;
		capabilitySaving = new Set();
		capabilitySaved = false;
		capabilityError = '';
	}

	$: if (
		show &&
		tab === 'capabilities' &&
		capabilityDefaults === null &&
		!capabilityLoading &&
		!capabilityError
	) {
		void loadCapabilityDefaults();
	}

	async function loadCapabilityDefaults() {
		capabilityController?.abort();
		const controller = new AbortController();
		capabilityController = controller;
		capabilityLoading = true;
		capabilityError = '';
		try {
			const modes = await getAgentModes(localStorage.token, controller.signal);
			if (!controller.signal.aborted) capabilityDefaults = modes.capability_defaults;
		} catch {
			if (!controller.signal.aborted)
				capabilityError = $i18n.t('Failed to load capability defaults');
		} finally {
			if (!controller.signal.aborted) capabilityLoading = false;
		}
	}

	function capabilityChecked(
		value: ModeCapabilityDefaults | null,
		mode: BuiltinAgentMode,
		capability: OptionalModeCapability
	): boolean {
		const defaults: Partial<Record<OptionalModeCapability, boolean>> = value?.[mode] ?? {};
		return defaults[capability] === true;
	}

	function setCapabilityChoice(
		mode: BuiltinAgentMode,
		capability: OptionalModeCapability,
		enabled: boolean
	) {
		if (capabilityDefaults === null) return;
		capabilityDefaults = {
			...capabilityDefaults,
			[mode]: { ...capabilityDefaults[mode], [capability]: enabled }
		};
	}

	async function toggleCapability(mode: BuiltinAgentMode, capability: OptionalModeCapability) {
		const key = `${mode}:${capability}`;
		if (capabilityLoading || capabilitySaving.has(key) || capabilityDefaults === null) return;
		const owner = capabilityOwner;
		const controller = capabilityController;
		const previous = capabilityChecked(capabilityDefaults, mode, capability);
		setCapabilityChoice(mode, capability, !previous);
		capabilitySaving = new Set([...capabilitySaving, key]);
		capabilitySaved = false;
		capabilityError = '';
		try {
			const saved = await setDefaultModeCapability(
				localStorage.token,
				mode,
				capability,
				!previous,
				controller?.signal
			);
			if (controller?.signal.aborted || capabilityOwner !== owner) return;
			setCapabilityChoice(mode, capability, capabilityChecked(saved, mode, capability));
			capabilitySaved = true;
		} catch {
			if (controller?.signal.aborted || capabilityOwner !== owner) return;
			setCapabilityChoice(mode, capability, previous);
			capabilityError = $i18n.t('Failed to save capability defaults');
		} finally {
			if (!controller?.signal.aborted && capabilityOwner === owner) {
				capabilitySaving = new Set([...capabilitySaving].filter((item) => item !== key));
			}
		}
	}

	$: if ($skillMarketSelection) {
		selectedId = $skillMarketSelection; tab = 'skills'; query = ''; mobileDetail = true;
		skillMarketSelection.set(null);
	}

	$: searching = query.trim() !== '';
	$: search = createMarketSearch($i18n.getFixedT($i18n.language));
	$: skills = searching
		? search(query)
		: MARKET_CATEGORIES.flatMap(({ id }) => MARKET_SKILLS.filter((skill) => skill.category === id));
	$: sections = searching
		? [{ id: 'results', label: '', skills }]
		: MARKET_CATEGORIES.map((category) => ({
				...category,
				skills: skills.filter((skill) => skill.category === category.id)
			}));
	$: selected = skills.find((skill) => skill.id === selectedId) ?? skills[0];
	$: busy = invoking !== '';

	async function selectSkill(id: string) {
		selectedId = id;
		mobileDetail = true;
		await tick();
		detailPane?.scrollTo({ top: 0 });
	}

	async function useSkill(id: string, prompt = '', enableSubagents = false) {
		if (busy) return;
		const current = uuidv4();
		requestId = current;
		invoking = id;
		clearTimeout(useTimer);
		useTimer = setTimeout(() => {
			if (requestId !== current || invoking === '') return;
			invoking = '';
			error = $i18n.t('The composer is unavailable. Try again shortly.');
		}, USE_TIMEOUT_MS);
		error = '';
		const detail = { skillId: id, prompt: id === 'professional-search' ? '' : prompt, enableSubagents, requestId, folder: $selectedFolder };
		try {
			const event = new CustomEvent('wangh:skill-draft', { detail, cancelable: true });
			window.dispatchEvent(event);
			if (!event.defaultPrevented) {
				pendingSkillDraft.set(detail);
				await goto('/');
			}
		} catch (reason) {
			invoking = '';
			error = reason instanceof Error ? reason.message : String(reason);
		}
	}

	onMount(() => {
		const onUseResult = (event: Event) => {
			const result = (event as CustomEvent).detail;
			if (result.requestId !== requestId) return;
			clearTimeout(useTimer);
			invoking = '';
			if (result.ok) {
				show = false;
			} else error = result.error || $i18n.t('The composer is unavailable. Try again shortly.');
		};
		window.addEventListener('wangh:skill-market-use-result', onUseResult);
		return () => {
			capabilityController?.abort();
			clearTimeout(useTimer);
			window.removeEventListener('wangh:skill-market-use-result', onUseResult);
		};
	});
</script>

<Modal
	bind:show
	size="lg"
	initialFocus="#skill-market-heading"
	containerClassName="p-0"
	className="bg-white dark:bg-gray-900 rounded-lg"
>
	<section class="market" aria-label={$i18n.t('market')}>
		<header class="market-header">
			<h2 id="skill-market-heading" tabindex="-1" class="text-lg font-semibold focus:outline-none">
				{$i18n.t('market')}
			</h2>
			<Tooltip content={$i18n.t('Close')}>
				<button
					type="button"
					class="icon-button"
					aria-label={$i18n.t('Close')}
					on:click={() => (show = false)}><XMark className="size-5" /></button
				>
			</Tooltip>
		</header>
		<div class="market-tabs" role="tablist" aria-label={$i18n.t('market')}>
			{#each ['skills', 'capabilities', 'prices'] as item}
				<button
					type="button"
					role="tab"
					aria-selected={tab === item}
					class:chosen={tab === item}
					on:click={() => {
						tab = item as typeof tab;
					}}
				>
					{$i18n.t(
						item === 'skills'
							? 'Skills'
							: item === 'prices'
								? 'Model information'
								: 'Mode capabilities'
					)}
				</button>
			{/each}
		</div>
		{#if error}
			<div role="alert" class="market-error">
				<span>{error}</span>
			</div>
		{/if}
		{#if tab === 'skills'}
			<div class="skill-browser" class:show-detail={mobileDetail}>
				<aside class="skill-list" aria-label={$i18n.t('Skills')}>
					<div class="skill-search">
						<Search className="size-3.5" strokeWidth="2" />
						<input
							type="search"
							bind:value={query}
							placeholder={$i18n.t('Search Skills')}
							aria-label={$i18n.t('Search Skills')}
							title={$i18n.t('Search by task, such as PPT, flowchart, thesis or weekly report')}
						/>
					</div>
					{#each sections as section (section.id)}
						{#if section.skills.length > 0}
							<div class="skill-section">
								{#if section.label}<h3 class="skill-section-title">
										{$i18n.t(section.label)}
									</h3>{/if}
								<div class="skill-items">
									{#each section.skills as skill (skill.id)}
										<div class="skill-row" class:selected={selected?.id === skill.id}>
											<button
												type="button"
												class="skill-select"
												aria-pressed={selected?.id === skill.id}
												on:click={() => selectSkill(skill.id)}
											>
												<span class="skill-icon" data-kind={skill.icon}
													><svelte:component this={icons[skill.icon]} className="size-5" /></span
												>
												<span>{$i18n.t(skill.name)}</span>
											</button>
										</div>
									{/each}
								</div>
							</div>
						{/if}
					{/each}
					{#if skills.length === 0}<p class="px-4 py-8 text-sm text-gray-500">
							{$i18n.t('No results found')}
						</p>{/if}
				</aside>
				<div class="skill-detail" bind:this={detailPane}>
					{#if selected}
						<button type="button" class="mobile-back" on:click={() => (mobileDetail = false)}
							><ArrowLeft className="size-4" />{$i18n.t('Skills')}</button
						>
						<div class="detail-heading">
							<span class="skill-icon detail-icon" data-kind={selected.icon}
								><svelte:component this={icons[selected.icon]} className="size-6" /></span
							>
							<div class="min-w-0 flex-1">
								<div class="flex items-center justify-between gap-3">
									<h3 class="min-w-0 text-xl font-semibold">{$i18n.t(selected.name)}</h3>
									{#if selected.id === 'professional-search'}
										<button
											type="button"
											disabled={busy}
											aria-busy={invoking === selected.id}
											class="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full bg-gray-100 px-3 py-1.5 text-xs font-medium text-gray-800 transition hover:bg-gray-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-400 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-gray-850 dark:text-gray-200 dark:hover:bg-gray-800"
											on:click={() => useSkill(selected.id)}
										>
											{$i18n.t('Enable')}
											{#if invoking === selected.id}<Spinner className="size-3.5" />{:else}<ArrowRight className="size-3.5" />{/if}
										</button>
									{/if}
								</div>
								<p class="mt-2 text-sm leading-6 text-gray-500 dark:text-gray-400">
									{$i18n.t(selected.description)}
								</p>
							</div>
						</div>
						<dl class="skill-facts">
							<div>
								<dt>{$i18n.t('Input')}</dt>
								<dd>{$i18n.t(selected.input)}</dd>
							</div>
							<div>
								<dt>{$i18n.t('Output')}</dt>
								<dd>{$i18n.t(selected.output)}</dd>
							</div>
						</dl>
						<div class="example-heading">
							<h4 class="text-sm font-semibold">{$i18n.t('Examples')}</h4>
						</div>
						<div class="example-list">
							{#each selected.examples as example}
								<div class="example-row">
									<div class="min-w-0 flex-1">
										<h5 class="text-sm font-medium">{$i18n.t(example.title)}</h5>
										<p class="mt-1.5 text-sm leading-6 text-gray-500 dark:text-gray-400">
											{$i18n.t(example.prompt)}
										</p>
									</div>
									{#if selected.id !== 'professional-search'}
									<Tooltip content={$i18n.t('Use example')}>
										<button
											type="button"
											class="icon-button example-use"
											aria-label={$i18n.t('Use example') + ': ' + $i18n.t(example.title)}
											disabled={busy}
									on:click={() => useSkill(selected.id, $i18n.t(example.prompt), 'enableSubagents' in example && example.enableSubagents === true)}
											><ArrowRight className="size-4" /></button
										>
									</Tooltip>
									{/if}
								</div>
							{/each}
						</div>
					{/if}
				</div>
			</div>
		{:else if tab === 'prices'}
			<ModelPrices />
		{:else}
			<div class="capabilities">
				{#if capabilitySaving.size > 0 || (capabilitySaved && !capabilityError)}
					<div class="capability-save-state" role="status" aria-live="polite">
						{capabilitySaving.size > 0 ? $i18n.t('Saving...') : $i18n.t('Saved')}
					</div>
				{/if}
				{#if capabilityError}
					<div
						role="alert"
						class="mb-2 flex items-center justify-between gap-3 text-xs text-red-500"
					>
						<span>{capabilityError}</span>
						{#if capabilityDefaults === null}<button type="button" on:click={loadCapabilityDefaults}
								>{$i18n.t('Retry')}</button
							>{/if}
					</div>
				{/if}
				<table>
					<thead
						><tr
							><th scope="col">{$i18n.t('Capability')}</th><th scope="col">Chat</th><th scope="col"
								>Work</th
							></tr
						></thead
					>
					<tbody>
						{#each capabilities as capability}
							<tr>
								<th scope="row"
									><Tooltip
										content={capability.hint ? $i18n.t(capability.hint) : ''}
										tippyOptions={{ maxWidth: 220 }}
										><span class="capability-name"
											><span class="capability-icon"
												>{#if capability.file}<FileTypeIcon
														name={capability.file}
													/>{:else}<svelte:component
														this={capability.icon}
														className="size-4 shrink-0"
													/>{/if}</span
											><span>{$i18n.t(capability.label)}</span></span
										></Tooltip
									></th
								>
								{#each [capability.chat, capability.work] as status, modeIndex}
									<td
										><div class="status-cell">
											{#if status === 'Manual' && capability.option}
												{@const mode = capabilityModes[modeIndex]}
												<Tooltip content={$i18n.t('Use by default in new chats')}>
													<span
														class="capability-status"
														aria-busy={capabilitySaving.has(`${mode}:${capability.option}`)}
													>
														<Checkbox
															state={capabilityChecked(capabilityDefaults, mode, capability.option)
																? 'checked'
																: 'unchecked'}
															ariaLabel={`${modeIndex === 0 ? 'Chat' : 'Work'}: ${$i18n.t(capability.label)}`}
															disabled={capabilityLoading ||
																capabilitySaving.has(`${mode}:${capability.option}`) ||
																capabilityDefaults === null}
															disabledClassName="opacity-60 cursor-wait"
															on:change={() => toggleCapability(mode, capability.option!)}
														/>
													</span>
												</Tooltip>
											{:else}
												<Tooltip
													content={$i18n.t(
														status === 'Built in' || status === 'Enabled by default'
															? 'Automatically enabled'
															: status
													)}
												>
													<span
														class="capability-status"
														aria-label={$i18n.t(
															status === 'Built in' || status === 'Enabled by default'
																? 'Automatically enabled'
																: status
														)}
													>
														{#if status === 'Unavailable'}<Minus className="size-4" />
														{:else}<span class="default-check"><Check className="size-3.5" /></span
															>{/if}
													</span>
												</Tooltip>
											{/if}
										</div></td
									>
								{/each}
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/if}
	</section>
</Modal>

<style>
	.market {
		display: flex;
		height: min(780px, 88dvh);
		min-height: 0;
		min-width: 0;
		flex-direction: column;
		letter-spacing: 0;
	}
	.market-header {
		display: flex;
		flex-shrink: 0;
		align-items: center;
		justify-content: space-between;
		gap: 12px;
		padding: 18px 24px;
	}
	.market-tabs {
		display: flex;
		flex-shrink: 0;
		gap: 24px;
		border-bottom: 1px solid rgb(128 128 128 / 0.14);
		padding: 0 24px;
	}
	.market-tabs button {
		border-bottom: 2px solid transparent;
		padding: 10px 0 13px;
		font-size: 14px;
		color: #737373;
	}
	.market-tabs .chosen {
		border-bottom-color: currentColor;
		font-weight: 500;
		color: inherit;
	}
	.icon-button {
		display: inline-flex;
		width: 32px;
		height: 32px;
		flex-shrink: 0;
		align-items: center;
		justify-content: center;
		border-radius: 6px;
	}
	.icon-button:hover:not(:disabled) {
		background: rgb(128 128 128 / 0.1);
	}
	button:disabled {
		opacity: 0.35;
	}
	button:focus-visible,
	input:focus-visible {
		outline: 2px solid #478ec3;
		outline-offset: 2px;
	}
	.market-error {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 8px;
		padding: 10px 24px;
		color: #b63838;
		font-size: 13px;
		overflow-wrap: anywhere;
	}
	.skill-browser {
		display: grid;
		grid-template-columns: 232px minmax(0, 1fr);
		min-width: 0;
		min-height: 0;
		flex: 1;
	}
	.skill-list {
		min-height: 0;
		min-width: 0;
		overflow-y: auto;
		border-right: 1px solid rgb(128 128 128 / 0.12);
		padding: 18px 10px;
	}
	.skill-search {
		position: relative;
		margin: 0 6px 14px;
	}
	.skill-search :global(svg) {
		position: absolute;
		top: 50%;
		left: 10px;
		transform: translateY(-50%);
		color: #8a8a8a;
		pointer-events: none;
	}
	.skill-search input {
		width: 100%;
		min-width: 0;
		border: 1px solid rgb(128 128 128 / 0.16);
		border-radius: 6px;
		background: transparent;
		padding: 9px 10px 9px 30px;
		font-size: 13px;
	}
	.skill-section + .skill-section {
		margin-top: 14px;
	}
	.skill-section-title {
		padding: 0 6px 6px;
		font-size: 11px;
		font-weight: 600;
		line-height: 16px;
		color: #8a8a8a;
	}
	.skill-items {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}
	.skill-row {
		display: flex;
		align-items: center;
		gap: 2px;
		border-radius: 6px;
		padding-right: 5px;
	}
	.skill-row.selected {
		background: rgb(128 128 128 / 0.09);
	}
	.skill-select {
		display: flex;
		flex: 1;
		align-items: center;
		gap: 10px;
		min-width: 0;
		padding: 10px 6px;
		font-size: 13px;
		text-align: start;
		line-height: 20px;
	}
	.skill-select > span:last-child {
		min-width: 0;
		overflow-wrap: anywhere;
	}
	.skill-icon {
		display: flex;
		flex: 0 0 34px;
		width: 34px;
		height: 34px;
		align-items: center;
		justify-content: center;
		border-radius: 7px;
		background: #edf4fc;
		color: #3c72a3;
	}
	.skill-icon[data-kind='slides'] {
		background: #fbeef0;
		color: #b34859;
	}
	.skill-icon[data-kind='patent'] {
		background: #f5f1dd;
		color: #88702a;
	}
	.skill-icon[data-kind='article'] {
		background: #e9f5ed;
		color: #34815a;
	}
	.skill-icon[data-kind='charts'],
	.skill-icon[data-kind='report'] {
		background: #edf1f7;
		color: #626ba2;
	}
	.skill-detail {
		min-height: 0;
		min-width: 0;
		overflow-y: auto;
		overscroll-behavior: contain;
		padding: 28px;
		overflow-wrap: anywhere;
	}
	.detail-heading {
		display: flex;
		align-items: flex-start;
		gap: 14px;
	}
	.detail-icon {
		flex-basis: 46px;
		width: 46px;
		height: 46px;
	}
	.skill-facts {
		display: grid;
		gap: 10px;
		margin: 22px 0 26px;
		padding-bottom: 22px;
		border-bottom: 1px solid rgb(128 128 128 / 0.14);
		font-size: 13px;
		line-height: 21px;
	}
	.skill-facts > div {
		display: grid;
		grid-template-columns: 54px minmax(0, 1fr);
		gap: 16px;
	}
	.skill-facts dt {
		color: #888;
	}
	.example-heading {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 12px;
	}
	.example-row {
		display: flex;
		align-items: flex-start;
		gap: 14px;
		padding: 20px 0;
		border-bottom: 1px solid rgb(128 128 128 / 0.12);
	}
	.example-row:last-child {
		border-bottom: 0;
	}
	.example-use {
		margin-top: -4px;
	}
	.mobile-back {
		display: none;
	}
	.capabilities {
		min-width: 0;
		min-height: 0;
		overflow-y: auto;
		padding: 12px 24px 24px;
	}
	.capabilities table {
		width: 100%;
		table-layout: fixed;
		border-collapse: collapse;
		font-size: 13px;
	}
	.capabilities th,
	.capabilities td {
		height: 48px;
		border-bottom: 1px solid rgb(128 128 128 / 0.12);
		text-align: center;
		padding: 8px;
		font-weight: 400;
	}
	.capabilities th:first-child {
		width: 46%;
		padding-left: 0;
		text-align: start;
	}
	.capabilities thead th {
		color: #888;
		font-size: 12px;
	}
	.capability-name {
		display: flex;
		align-items: center;
		gap: 10px;
		line-height: 20px;
		overflow-wrap: anywhere;
	}
	.capability-icon {
		display: inline-flex;
		width: 20px;
		height: 20px;
		flex-shrink: 0;
		align-items: center;
		justify-content: center;
		color: #8e9297;
	}
	.capability-save-state {
		display: flex;
		justify-content: flex-end;
		min-height: 20px;
		margin-bottom: 8px;
		color: #888;
		font-size: 12px;
	}
	.capability-status {
		display: inline-flex;
		width: 28px;
		height: 28px;
		align-items: center;
		justify-content: center;
		color: #8e9297;
		vertical-align: middle;
	}
	.status-cell {
		display: flex;
		height: 28px;
		align-items: center;
		justify-content: center;
	}
	.default-check {
		display: flex;
		width: 16px;
		height: 16px;
		align-items: center;
		justify-content: center;
		border: 1.5px solid currentColor;
		border-radius: 3px;
	}
	.default-check {
		border-color: #80878d;
		color: #454c52;
	}
	:global(.dark) .skill-icon {
		background: #25313e;
		color: #8eb6df;
	}
	:global(.dark) .skill-icon[data-kind='slides'] {
		background: #3b2a30;
		color: #e3a0ae;
	}
	:global(.dark) .skill-icon[data-kind='patent'] {
		background: #363323;
		color: #cfc18a;
	}
	:global(.dark) .skill-icon[data-kind='article'] {
		background: #26382d;
		color: #93c5a2;
	}
	:global(.dark) .skill-icon[data-kind='charts'],
	:global(.dark) .skill-icon[data-kind='report'] {
		background: #2d3040;
		color: #aaaedb;
	}
	:global(.dark) .default-check {
		color: #ccd1d5;
		border-color: #8f969c;
	}
	@media (max-width: 640px) {
		.market {
			height: 88dvh;
		}
		.market-header {
			padding: 14px 18px;
		}
		.market-tabs {
			padding: 0 18px;
		}
		.skill-browser {
			grid-template-columns: minmax(0, 1fr);
		}
		.skill-list {
			border-right: 0;
			padding: 16px 12px;
		}
		.skill-select {
			padding: 13px 8px;
			font-size: 14px;
		}
		.skill-detail {
			display: none;
			padding: 18px;
		}
		.show-detail .skill-list {
			display: none;
		}
		.show-detail .skill-detail {
			display: block;
		}
		.mobile-back {
			display: flex;
			align-items: center;
			gap: 6px;
			margin-bottom: 20px;
			font-size: 13px;
			color: #888;
		}
		.detail-heading {
			gap: 12px;
		}
		.detail-heading h3 {
			font-size: 18px;
		}
		.skill-facts > div {
			grid-template-columns: 42px minmax(0, 1fr);
			gap: 10px;
		}
		.example-row {
			gap: 8px;
		}
		.capabilities {
			padding: 8px 18px 18px;
		}
		.capabilities table {
			font-size: 12px;
		}
		.capabilities th:first-child {
			width: 43%;
		}
		.capabilities th,
		.capabilities td {
			padding: 7px 3px;
		}
		.capability-name {
			gap: 7px;
		}
	}
</style>
