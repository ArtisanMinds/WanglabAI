<script lang="ts">
	import { formatTokenCount } from '$lib/utils/tokenEstimation';
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';

	import { onDestroy } from 'svelte';
	import { onMount, tick, getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';

	const i18n = getContext<Writable<i18nType>>('i18n');

	import { models, settings, user } from '$lib/stores';
	import {
		copyToClipboard as _copyToClipboard,
		sanitizeResponseContent,
		formatDate,
		removeAllDetails,
		stripCitationMarkers
	} from '$lib/utils';
	import { WEBUI_API_BASE_URL, WEBUI_BASE_URL } from '$lib/constants';

	import Name from './Name.svelte';
	import ProfileImage from './ProfileImage.svelte';
	import Skeleton from './Skeleton.svelte';
	import Image from '$lib/components/common/Image.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import WebSearchResults from './ResponseMessage/WebSearchResults.svelte';
	import DeleteConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';

	import Error from './Error.svelte';
	import Citations from './Citations.svelte';
	import CodeExecutions from './CodeExecutions.svelte';
	import ContentRenderer from './ContentRenderer.svelte';
	import FileItem from '$lib/components/common/FileItem.svelte';
	import StatusHistory from './ResponseMessage/StatusHistory.svelte';
	import FullHeightIframe from '$lib/components/common/FullHeightIframe.svelte';
	import ArrowDownTray from '$lib/components/icons/ArrowDownTray.svelte';
	import Branch from '$lib/components/icons/Branch.svelte';

	const getImageFileUrl = (file: { url?: string; content_type?: string }) => {
		const url = file?.url ?? '';
		if (!url) {
			return '';
		}
		if (url.startsWith('http://') || url.startsWith('https://')) {
			return url;
		}
		if (url.startsWith('/')) {
			return `${WEBUI_BASE_URL}${url}`;
		}
		return `${WEBUI_API_BASE_URL}/files/${url}/content`;
	};

	interface MessageType {
		id: string;
		model: string;
		content: string;
		files?: { type: string; url: string; content_type?: string; name?: string; size?: number }[];
		timestamp: number;
		role: string;
		statusHistory?: {
			done: boolean;
			action: string;
			description: string;
			hidden?: boolean;
			urls?: string[];
			query?: string;
		}[];
		status?: {
			done: boolean;
			action: string;
			description: string;
			hidden?: boolean;
			urls?: string[];
			query?: string;
		};
		done: boolean;
		error?: boolean | { content: string };
		sources?: import('svelte').ComponentProps<typeof Citations>['sources'];
		citations?: import('svelte').ComponentProps<typeof Citations>['sources'];
		embeds?: string[];
		code_executions?: {
			uuid: string;
			name: string;
			code: string;
			language?: string;
			result?: {
				error?: string;
				output?: string;
				files?: { name: string; url: string }[];
			};
		}[];
		usage?: {
			uncached_input_tokens?: number;
			cache_read_tokens?: number;
			cache_write_tokens?: number;
			input_tokens?: number;
			prompt_tokens?: number;
			output_tokens?: number;
			completion_tokens?: number;
			reasoning_tokens?: number;
			total_tokens?: number;
			cache_hit_ratio?: number;
			time_to_first_token_ms?: number;
			first_token_ms?: number;
			tokens_per_second?: number;
			llm_time_ms?: number;
			tool_time_ms?: number;
			agent_turns?: number;
			agent_steps?: number;
			total_time_ms?: number;
			cost?: number | string;
			total_cost?: number | string;
			total_price?: number | string;
			new_api_quota?: number | string;
			new_api_quota_per_unit?: number | string;
			new_api_billing_source?: string;
			[key: string]: unknown;
		};
		info?: {
			openai?: boolean;
			eval_count?: number;
			eval_duration?: number;
			prompt_eval_count?: number;
			prompt_eval_duration?: number;
			total_duration?: number;
			load_duration?: number;
			usage?: unknown;
		};
	}

	export let chatId = '';
	export let history;
	export let messageId;

	let message: MessageType = structuredClone(history.messages[messageId]);
	$: if (history.messages) {
		const source = history.messages[messageId];
		if (source) {
			// Fast path: O(1) check on the fields that change most often (content during streaming, done at end)
			// Avoids 2x O(n) JSON.stringify calls that are always true during streaming anyway
			if (message.content !== source.content || message.done !== source.done) {
				message = structuredClone(source);
			} else if (JSON.stringify(message) !== JSON.stringify(source)) {
				// Slow path: full comparison for infrequent changes (sources, status, etc.)
				message = structuredClone(source);
			}
		}
	}

	export let siblings;

	export let gotoMessage: Function = () => {};
	export let showPreviousMessage: Function;
	export let showNextMessage: Function;

	export let updateChat: Function;
	export let editMessage: Function;
	export let saveMessage: Function;
	export let deleteMessage: Function;

	$: {
		void saveMessage;
		void submitMessage;
	}

	export let submitMessage: Function;
	export let regenerateResponse: Function;

	export let onBranchMessage: Function = () => {};
	export let branchingMessageId: string | null = null;
	export let branchSupported = false;

	export let isLastMessage = true;
	export let readOnly = false;
	export let editCodeBlock = true;
	export let topPadding = false;

	let citationsElement: Citations;

	let contentContainerElement: HTMLDivElement;
	let buttonsContainerElement: HTMLDivElement;
	let showDeleteConfirm = false;

	let model = null;
	$: model = $models.find((m) => m.id === message.model);

	let edit = false;
	let editedContent = '';
	let editTextAreaElement: HTMLTextAreaElement;

	let messageIndexEdit = false;

	const formatDurationMs = (value: unknown) => {
		const ms = Number(value);
		if (!Number.isFinite(ms) || ms < 0) {
			return '-';
		}
		if (ms < 1000) {
			return `${Math.round(ms)} ms`;
		}
		if (ms < 10_000) {
			return `${(ms / 1000).toFixed(2)} s`;
		}
		return `${(ms / 1000).toFixed(1)} s`;
	};

	const formatUsageCost = (value: unknown) => {
		if (value === null || value === undefined || value === '') {
			return '-';
		}
		const number = Number(value);
		return Number.isFinite(number)
			? new Intl.NumberFormat(undefined, { maximumFractionDigits: 8 }).format(number)
			: String(value);
	};

	const usageNumber = (
		usage: NonNullable<MessageType['usage']>,
		...keys: (keyof NonNullable<MessageType['usage']>)[]
	): number | null => {
		for (const key of keys) {
			const value = usage[key];
			if (value === null || value === undefined || value === '') continue;
			const number = Number(value);
			if (Number.isFinite(number)) return number;
		}
		return null;
	};


	const getUsageSummary = (usage: MessageType['usage']) => {
		if (!usage) {
			return '';
		}

		const uncachedInput = usageNumber(usage, 'uncached_input_tokens');
		const cacheRead = usageNumber(usage, 'cache_read_tokens');
		const cacheWrite = usageNumber(usage, 'cache_write_tokens');
		const input = usageNumber(usage, 'input_tokens', 'prompt_tokens');
		const output = usageNumber(usage, 'output_tokens', 'completion_tokens');
		const reasoning = usageNumber(usage, 'reasoning_tokens');
		const total = usageNumber(usage, 'total_tokens');
		const ttft = usageNumber(usage, 'time_to_first_token_ms', 'first_token_ms');
		const tokensPerSecond = usageNumber(usage, 'tokens_per_second');
		const llmTime = usageNumber(usage, 'llm_time_ms');
		const toolTime = usageNumber(usage, 'tool_time_ms');
		const turns = usageNumber(usage, 'agent_turns');
		const steps = usageNumber(usage, 'agent_steps');
		const totalTime = usageNumber(usage, 'total_time_ms');
		const newApiQuota = usageNumber(usage, 'new_api_quota');
		const newApiQuotaPerUnit = usageNumber(usage, 'new_api_quota_per_unit');
		const upstreamCost =
			usage.new_api_billing_source === 'new_api' &&
			newApiQuota !== null &&
			newApiQuota >= 0 &&
			newApiQuotaPerUnit !== null &&
			newApiQuotaPerUnit > 0
				? newApiQuota / newApiQuotaPerUnit
				: null;
		const cost = upstreamCost ?? usage.total_cost ?? usage.total_price ?? usage.cost;
		const promptBuckets = [uncachedInput, cacheRead, cacheWrite];
		const billedInput = promptBuckets.every((value) => value !== null)
			? promptBuckets.reduce<number>((sum, value) => sum + (value ?? 0), 0)
			: null;
		const reportedCacheHit = usageNumber(usage, 'cache_hit_ratio');
		const cacheHit =
			billedInput === 0
				? null
				: (reportedCacheHit ??
					(billedInput !== null && cacheRead !== null ? cacheRead / billedInput : null));
		const lines: string[] = [];
		const tokenLine = (label: string, value: number | null) => {
			if (value !== null) lines.push(`${label}: ${formatTokenCount(value)}`);
		};

		if (uncachedInput !== null) {
			tokenLine($i18n.t('Uncached input'), uncachedInput);
		} else {
			tokenLine($i18n.t('Input'), input);
		}
		tokenLine($i18n.t('Cache read'), cacheRead);
		tokenLine($i18n.t('Output'), output);
		tokenLine($i18n.t('Reasoning'), reasoning);
		tokenLine($i18n.t('Total'), total);
		if (cacheHit !== null) {
			const ratio = cacheHit <= 1 ? cacheHit * 100 : cacheHit;
			lines.push(`${$i18n.t('Cache hit')}: ${Math.max(0, ratio).toFixed(1)}%`);
		}
		if (ttft !== null) lines.push(`TTFT: ${formatDurationMs(ttft)}`);
		if (tokensPerSecond !== null) lines.push(`TPS: ${tokensPerSecond.toFixed(1)}`);
		if (llmTime !== null) lines.push(`${$i18n.t('LLM time')}: ${formatDurationMs(llmTime)}`);
		if (toolTime !== null) lines.push(`${$i18n.t('Tool time')}: ${formatDurationMs(toolTime)}`);
		if (turns !== null) lines.push(`${$i18n.t('Turn')}: ${formatTokenCount(turns)}`);
		if (steps !== null) lines.push(`${$i18n.t('Steps')}: ${formatTokenCount(steps)}`);
		if (totalTime !== null) {
			lines.push(`${$i18n.t('Total Time')}: ${formatDurationMs(totalTime)}`);
		}
		if (cost !== null && cost !== undefined && cost !== '') {
			lines.push(`${$i18n.t('Provider cost')}: ${formatUsageCost(cost)}`);
		}

		return lines.join('\n');
	};

	const triggerRegenerateResponse = () => {
		regenerateResponse(message);
	};

	const copyToClipboard = async (text) => {
		text = removeAllDetails(text);
		text = stripCitationMarkers(text);

		const res = await _copyToClipboard(text, null, $settings?.copyFormatted ?? false);
		if (res) {
			toast.success($i18n.t('Copying to clipboard was successful!'));
		}
	};

	let preprocessedDetailsCache = [];

	function preprocessForEditing(content: string): string {
		// Replace <details>...</details> with unique ID placeholder
		const detailsBlocks = [];
		let i = 0;

		content = content.replace(/<details[\s\S]*?<\/details>/gi, (match) => {
			detailsBlocks.push(match);
			return `<details id="__DETAIL_${i++}__"/>`;
		});

		// Store original blocks in the editedContent or globally (see merging later)
		preprocessedDetailsCache = detailsBlocks;

		return content;
	}

	function postprocessAfterEditing(content: string): string {
		const restoredContent = content.replace(
			/<details id="__DETAIL_(\d+)__"\/>/g,
			(_, index) => preprocessedDetailsCache[parseInt(index)] || ''
		);

		return restoredContent;
	}

	const editMessageHandler = async () => {
		edit = true;

		editedContent = preprocessForEditing(message.content);

		await tick();

		const messagesContainer = document.getElementById('messages-container');
		const savedScrollTop = messagesContainer?.scrollTop;

		editTextAreaElement.style.height = '';
		editTextAreaElement.style.height = `${editTextAreaElement.scrollHeight}px`;

		if (messagesContainer) messagesContainer.scrollTop = savedScrollTop;
	};

	const editMessageConfirmHandler = async () => {
		const messageContent = postprocessAfterEditing(editedContent ? editedContent : '');
		editMessage(message.id, { content: messageContent }, false);

		edit = false;
		editedContent = '';

		await tick();
	};

	const saveAsCopyHandler = async () => {
		const messageContent = postprocessAfterEditing(editedContent ? editedContent : '');

		editMessage(message.id, { content: messageContent });

		edit = false;
		editedContent = '';

		await tick();
	};

	const cancelEditMessage = async () => {
		edit = false;
		editedContent = '';
		await tick();
	};

	const deleteMessageHandler = async () => {
		deleteMessage(message.id);
	};

	$: if (!edit) {
		(async () => {
			await tick();
		})();
	}

	const buttonsWheelHandler = (event: WheelEvent) => {
		if (buttonsContainerElement) {
			if (buttonsContainerElement.scrollWidth <= buttonsContainerElement.clientWidth) {
				// If the container is not scrollable, horizontal scroll
				return;
			} else {
				event.preventDefault();

				if (event.deltaY !== 0) {
					// Adjust horizontal scroll position based on vertical scroll
					buttonsContainerElement.scrollLeft += event.deltaY;
				}
			}
		}
	};

	const contentCopyHandler = (e) => {
		if (contentContainerElement) {
			e.preventDefault();
			const selection = window.getSelection();
			if (!selection || selection.rangeCount === 0 || selection.isCollapsed) {
				return;
			}
			const range = selection.getRangeAt(0);
			const tempDiv = document.createElement('div');
			tempDiv.appendChild(range.cloneContents());
			tempDiv.querySelectorAll('[data-citation-copy-exclude="true"]').forEach((node) => {
				node.remove();
			});

			tempDiv.querySelectorAll('table').forEach((table) => {
				table.style.borderCollapse = 'collapse';
				table.style.width = 'auto';
				table.style.tableLayout = 'auto';
			});

			tempDiv.querySelectorAll('th').forEach((th) => {
				th.style.whiteSpace = 'nowrap';
				th.style.padding = '4px 8px';
			});

			e.clipboardData.setData('text/html', tempDiv.innerHTML);
			e.clipboardData.setData('text/plain', stripCitationMarkers(tempDiv.textContent ?? ''));
		}
	};

	onMount(async () => {
		await tick();
		if (buttonsContainerElement) {
			buttonsContainerElement.addEventListener('wheel', buttonsWheelHandler);
		}

		if (contentContainerElement) {
			contentContainerElement.addEventListener('copy', contentCopyHandler);
		}
	});

	onDestroy(() => {
		if (buttonsContainerElement) {
			buttonsContainerElement.removeEventListener('wheel', buttonsWheelHandler);
		}

		if (contentContainerElement) {
			contentContainerElement.removeEventListener('copy', contentCopyHandler);
		}
	});
</script>

<DeleteConfirmDialog
	bind:show={showDeleteConfirm}
	title={$i18n.t('Delete message?')}
	on:confirm={() => {
		deleteMessageHandler();
	}}
/>

{#key message.id}
	<div
		class=" flex w-full message-{message.id}"
		id="message-{message.id}"
		dir={$settings?.chatDirection === 'RTL' ? 'rtl' : $settings?.chatDirection === 'LTR' ? 'ltr' : 'auto'}
		style="scroll-margin-top: 3rem;"
	>
		<div class={`shrink-0 ltr:mr-3 rtl:ml-3 hidden @lg:flex mt-1 `}>
			<ProfileImage
				src={`${WEBUI_API_BASE_URL}/models/model/profile/image?id=${model?.id}&lang=${$i18n.language}`}
				className={'size-8 assistant-message-profile-image'}
			/>
		</div>

		<div class="flex-auto w-0 pl-1 relative">
			<Name>
				<Tooltip content={model?.name ?? message.model} placement="top-start">
					<span id="response-message-model-name" class="line-clamp-1 text-black dark:text-white">
						{model?.name ?? message.model}
					</span>
				</Tooltip>

				{#if message.timestamp}
					<div
						class="self-center text-xs font-medium first-letter:capitalize ml-0.5 translate-y-[1px] {($settings?.highContrastMode ??
						false)
							? 'dark:text-gray-100 text-gray-900'
							: 'invisible group-hover:visible transition text-gray-400'}"
					>
						<Tooltip content={dayjs(message.timestamp * 1000).format('LLLL')}>
							<span class="line-clamp-1"
								>{$i18n.t(formatDate(message.timestamp * 1000), {
									LOCALIZED_TIME: dayjs(message.timestamp * 1000).format('LT'),
									LOCALIZED_DATE: dayjs(message.timestamp * 1000).format('L')
								})}</span
							>
						</Tooltip>
					</div>
				{/if}
			</Name>

			<div>
				<div class="chat-{message.role} w-full min-w-full markdown-prose">
					<div>
						{#if model?.info?.meta?.capabilities?.status_updates ?? true}
							<StatusHistory statusHistory={message?.statusHistory} />
						{/if}

						{#if message?.files && message.files?.filter((f) => f.type === 'image').length > 0}
							<div
								class="my-1 w-full flex overflow-x-auto gap-2 flex-wrap"
								dir={$settings?.chatDirection === 'RTL' ? 'rtl' : $settings?.chatDirection === 'LTR' ? 'ltr' : 'auto'}
							>
								{#each message.files as file}
									<div>
										{#if file.type === 'image' || (file?.content_type ?? '').startsWith('image/')}
											{@const imageFileUrl = getImageFileUrl(file)}
											<div class="relative group/image w-fit">
												<Image src={file.url} alt={message.content} />
												{#if imageFileUrl}
													<Tooltip content={$i18n.t('Download image')}>
														<a
															class="absolute right-2 top-2 flex size-8 items-center justify-center rounded-full bg-black/65 text-white opacity-0 shadow-sm transition hover:bg-black/80 group-hover/image:opacity-100"
															href={imageFileUrl}
															download
															target="_blank"
															rel="noreferrer"
															aria-label={$i18n.t('Download image')}
															on:click={(event) => event.stopPropagation()}
														>
															<ArrowDownTray className="size-4" strokeWidth="2" />
														</a>
													</Tooltip>
												{/if}
											</div>
										{:else}
											<FileItem
												item={file}
												url={file.url}
												name={file.name}
												type={file.type}
												size={file?.size}
												small={true}
											/>
										{/if}
									</div>
								{/each}
							</div>
						{/if}

						{#if message?.embeds && message.embeds.length > 0}
							<div
								class="my-1 w-full flex overflow-x-auto gap-2 flex-wrap"
								id={`${message.id}-embeds-container`}
							>
								{#each message.embeds as embed, idx}
									<div class="my-2 w-full" id={`${message.id}-embeds-${idx}`}>
										<FullHeightIframe
											src={embed}
											allowScripts={true}
											allowForms={true}
											allowSameOrigin={$settings?.iframeSandboxAllowSameOrigin ?? false}
											allowPopups={true}
										/>
									</div>
								{/each}
							</div>
						{/if}

						{#if edit === true}
							<div class="w-full bg-gray-50 dark:bg-gray-800 rounded-3xl px-5 py-3 my-2">
								<textarea
									id="message-edit-{message.id}"
									bind:this={editTextAreaElement}
									class=" bg-transparent outline-hidden w-full resize-none"
									bind:value={editedContent}
									on:input={(e) => {
										const messagesContainer = document.getElementById('messages-container');
										const savedScrollTop = messagesContainer?.scrollTop;

										e.currentTarget.style.height = '';
										e.currentTarget.style.height = `${e.currentTarget.scrollHeight}px`;

										if (messagesContainer) messagesContainer.scrollTop = savedScrollTop;
									}}
									on:keydown={(e) => {
										// Keep native text editing shortcuts inside this editor.
										e.stopPropagation();
										if (e.isComposing || e.keyCode === 229 || e.repeat) return;
										if (e.key === 'Escape') {
											e.preventDefault();
											cancelEditMessage();
										}

										const isCmdOrCtrlPressed = e.metaKey || e.ctrlKey;
										const isEnterPressed = e.key === 'Enter';

										if (isCmdOrCtrlPressed && isEnterPressed) {
											e.preventDefault();
											editMessageConfirmHandler();
										}
									}}
								></textarea>

								<div class=" mt-2 mb-1 flex justify-between text-sm font-medium">
									<div>
										<button
											id="save-new-message-button"
											class="px-3.5 py-1.5 bg-gray-50 hover:bg-gray-100 dark:bg-gray-800 dark:hover:bg-gray-700 border border-gray-100 dark:border-gray-700 text-gray-700 dark:text-gray-200 transition rounded-3xl"
											on:click={() => {
												saveAsCopyHandler();
											}}
										>
											{$i18n.t('Save As Copy')}
										</button>
									</div>

									<div class="flex space-x-1.5">
										<button
											id="close-edit-message-button"
											class="px-3.5 py-1.5 bg-white dark:bg-gray-900 hover:bg-gray-100 text-gray-800 dark:text-gray-100 transition rounded-3xl"
											on:click={() => {
												cancelEditMessage();
											}}
										>
											{$i18n.t('Cancel')}
										</button>

										<button
											id="confirm-edit-message-button"
											class="px-3.5 py-1.5 bg-gray-900 dark:bg-white hover:bg-gray-850 text-gray-100 dark:text-gray-800 transition rounded-3xl"
											on:click={() => {
												editMessageConfirmHandler();
											}}
										>
											{$i18n.t('Save')}
										</button>
									</div>
								</div>
							</div>
						{/if}

						<div
							bind:this={contentContainerElement}
							class="w-full flex flex-col relative {edit ? 'hidden' : ''}"
							id="response-content-container"
						>
							{#if message.content === '' && !message.error && ((model?.info?.meta?.capabilities?.status_updates ?? true) ? (message?.statusHistory ?? [...(message?.status ? [message?.status] : [])]).length === 0 || (message?.statusHistory?.at(-1)?.hidden ?? false) : true)}
								<Skeleton />
							{:else if message.content && message.error !== true}
								<!-- always show message contents even if there's an error -->
								<!-- unless message.error === true which is legacy error handling, where the error message is stored in message.content -->
								<ContentRenderer
									id={`${chatId}-${message.id}`}
									content={message.content}
									sources={message.sources}
									save={!readOnly}
									preview={!readOnly}
									{editCodeBlock}
									{topPadding}
									done={message?.done ?? false}
									{model}
									onSourceClick={async (id) => {
										if (citationsElement) {
											citationsElement?.showSourceModal(id);
										}
									}}
									onSave={({ raw, oldContent, newContent }) => {
										history.messages[message.id].content = history.messages[
											message.id
										].content.replace(raw, raw.replace(oldContent, newContent));

										updateChat();
									}}
								/>
							{/if}

							{#if message?.error}
								<Error content={(typeof message.error === 'object' ? message.error.content : undefined) ?? message.content} />
							{/if}

							{#if (message?.sources || message?.citations) && (model?.info?.meta?.capabilities?.citations ?? true)}
								<Citations
									bind:this={citationsElement}
									id={message?.id}
									{chatId}
									sources={message?.sources ?? message?.citations}
									{readOnly}
								/>
							{/if}

							{#if message.code_executions}
								<CodeExecutions codeExecutions={message.code_executions} />
							{/if}
						</div>
					</div>
				</div>

				{#if !edit}
					<div
						bind:this={buttonsContainerElement}
						class="flex justify-start overflow-x-auto buttons text-gray-600 dark:text-gray-500 mt-0.5"
					>
						{#if message.done || siblings.length > 1}
							{#if siblings.length > 1}
								<div class="flex self-center min-w-fit" dir="ltr">
									<button
										aria-label={$i18n.t('Previous message')}
										class="self-center p-1 hover:bg-black/5 dark:hover:bg-white/5 dark:hover:text-white hover:text-black rounded-md transition"
										on:click={() => {
											showPreviousMessage(message);
										}}
									>
										<svg
											aria-hidden="true"
											xmlns="http://www.w3.org/2000/svg"
											fill="none"
											viewBox="0 0 24 24"
											stroke="currentColor"
											stroke-width="2.5"
											class="size-3.5"
										>
											<path
												stroke-linecap="round"
												stroke-linejoin="round"
												d="M15.75 19.5 8.25 12l7.5-7.5"
											/>
										</svg>
									</button>

									{#if messageIndexEdit}
										<div
											class="text-sm flex justify-center font-semibold self-center dark:text-gray-100 min-w-fit"
										>
											<input
												id="message-index-input-{message.id}"
												type="number"
												value={siblings.indexOf(message.id) + 1}
												min="1"
												max={siblings.length}
												on:focus={(e) => {
													e.currentTarget.select();
												}}
												on:blur={(e) => {
													gotoMessage(message, Number(e.currentTarget.value) - 1);
													messageIndexEdit = false;
												}}
												on:keydown={(e) => {
													if (e.key === 'Enter') {
														gotoMessage(message, Number(e.currentTarget.value) - 1);
														messageIndexEdit = false;
													}
												}}
												class="bg-transparent font-semibold self-center dark:text-gray-100 min-w-fit outline-hidden"
											/>/{siblings.length}
										</div>
									{:else}
										<!-- svelte-ignore a11y-no-static-element-interactions -->
										<div
											class="text-sm tracking-widest font-semibold self-center dark:text-gray-100 min-w-fit"
											on:dblclick={async () => {
												messageIndexEdit = true;

												await tick();
												const input = document.getElementById(`message-index-input-${message.id}`);
												if (input instanceof HTMLInputElement) {
													input.focus();
													input.select();
												}
											}}
										>
											{siblings.indexOf(message.id) + 1}/{siblings.length}
										</div>
									{/if}

									<button
										class="self-center p-1 hover:bg-black/5 dark:hover:bg-white/5 dark:hover:text-white hover:text-black rounded-md transition"
										on:click={() => {
											showNextMessage(message);
										}}
										aria-label={$i18n.t('Next message')}
									>
										<svg
											xmlns="http://www.w3.org/2000/svg"
											fill="none"
											aria-hidden="true"
											viewBox="0 0 24 24"
											stroke="currentColor"
											stroke-width="2.5"
											class="size-3.5"
										>
											<path
												stroke-linecap="round"
												stroke-linejoin="round"
												d="m8.25 4.5 7.5 7.5-7.5 7.5"
											/>
										</svg>
									</button>
								</div>
							{/if}

							{#if message.done}
								{#if !readOnly && isLastMessage}
									{#if $user?.role === 'user' ? ($user?.permissions?.chat?.edit ?? true) : true}
										<Tooltip content={$i18n.t('Edit')} placement="bottom">
											<button
												aria-label={$i18n.t('Edit')}
												class="{isLastMessage || ($settings?.highContrastMode ?? false)
													? 'visible'
													: 'invisible group-hover:visible'} p-1.5 hover:bg-black/5 dark:hover:bg-white/5 rounded-lg dark:hover:text-white hover:text-black transition"
												on:click={() => {
													editMessageHandler();
												}}
											>
												<svg
													xmlns="http://www.w3.org/2000/svg"
													fill="none"
													viewBox="0 0 24 24"
													stroke-width="2.3"
													aria-hidden="true"
													stroke="currentColor"
													class="w-4 h-4"
												>
													<path
														stroke-linecap="round"
														stroke-linejoin="round"
														d="M16.862 4.487l1.687-1.688a1.875 1.875 0 112.652 2.652L6.832 19.82a4.5 4.5 0 01-1.897 1.13l-2.685.8.8-2.685a4.5 4.5 0 011.13-1.897L16.863 4.487zm0 0L19.5 7.125"
													/>
												</svg>
											</button>
										</Tooltip>
									{/if}
								{/if}

								<Tooltip content={$i18n.t('Copy')} placement="bottom">
									<button
										aria-label={$i18n.t('Copy')}
										class="{isLastMessage || ($settings?.highContrastMode ?? false)
											? 'visible'
											: 'invisible group-hover:visible'} p-1.5 hover:bg-black/5 dark:hover:bg-white/5 rounded-lg dark:hover:text-white hover:text-black transition copy-response-button"
										on:click={() => {
											copyToClipboard(message.content);
										}}
									>
										<svg
											xmlns="http://www.w3.org/2000/svg"
											fill="none"
											aria-hidden="true"
											viewBox="0 0 24 24"
											stroke-width="2.3"
											stroke="currentColor"
											class="w-4 h-4"
										>
											<path
												stroke-linecap="round"
												stroke-linejoin="round"
												d="M15.666 3.888A2.25 2.25 0 0013.5 2.25h-3c-1.03 0-1.9.693-2.166 1.638m7.332 0c.055.194.084.4.084.612v0a.75.75 0 01-.75.75H9a.75.75 0 01-.75-.75v0c0-.212.03-.418.084-.612m7.332 0c.646.049 1.288.11 1.927.184 1.1.128 1.907 1.077 1.907 2.185V19.5a2.25 2.25 0 01-2.25 2.25H6.75A2.25 2.25 0 014.5 19.5V6.257c0-1.108.806-2.057 1.907-2.185a48.208 48.208 0 011.927-.184"
											/>
										</svg>
									</button>
								</Tooltip>

								{#if !readOnly && branchSupported && !isLastMessage}
									<Tooltip
										content={$i18n.t(
											branchingMessageId === message.id ? 'Creating branch...' : 'Create branch'
										)}
										placement="bottom"
									>
										<button
											type="button"
											aria-label={$i18n.t('Create branch')}
											class="{isLastMessage || ($settings?.highContrastMode ?? false)
												? 'visible'
												: 'invisible group-hover:visible'} p-1.5 hover:bg-black/5 dark:hover:bg-white/5 rounded-lg dark:hover:text-white hover:text-black transition disabled:opacity-50"
											disabled={branchingMessageId !== null}
											on:click={() => onBranchMessage(message.id)}
										>
											<Branch className="w-4 h-4" strokeWidth="2.3" />
										</button>
									</Tooltip>
								{/if}

								{#if message.usage}
									<Tooltip
										content={message.usage
											? `<pre style="margin: 0;">${sanitizeResponseContent(
													getUsageSummary(message.usage)
												)}</pre>`
											: ''}
										tippyOptions={{ interactive: true }}
										placement="bottom"
									>
										<button
											aria-hidden="true"
											class=" {isLastMessage || ($settings?.highContrastMode ?? false)
												? 'visible'
												: 'invisible group-hover:visible'} p-1.5 hover:bg-black/5 dark:hover:bg-white/5 rounded-lg dark:hover:text-white hover:text-black transition whitespace-pre-wrap"
											id="info-{message.id}"
										>
											<svg
												aria-hidden="true"
												xmlns="http://www.w3.org/2000/svg"
												fill="none"
												viewBox="0 0 24 24"
												stroke-width="2.3"
												stroke="currentColor"
												class="w-4 h-4"
											>
												<path
													stroke-linecap="round"
													stroke-linejoin="round"
													d="M11.25 11.25l.041-.02a.75.75 0 011.063.852l-.708 2.836a.75.75 0 001.063.853l.041-.021M21 12a9 9 0 11-18 0 9 9 0 0118 0zm-9-3.75h.008v.008H12V8.25z"
												/>
											</svg>
										</button>
									</Tooltip>
								{/if}

								{#if !readOnly}
									{#if isLastMessage && ($user?.role === 'admin' || ($user?.permissions?.chat?.regenerate_response ?? true))}
										<Tooltip content={$i18n.t('Regenerate')} placement="bottom">
											<button
												type="button"
												aria-label={$i18n.t('Regenerate')}
												class="{isLastMessage
													? 'visible'
													: 'invisible group-hover:visible'} p-1.5 hover:bg-black/5 dark:hover:bg-white/5 rounded-lg dark:hover:text-white hover:text-black transition regenerate-response-button"
												on:click={triggerRegenerateResponse}
											>
												<svg
													xmlns="http://www.w3.org/2000/svg"
													fill="none"
													viewBox="0 0 24 24"
													stroke-width="2.3"
													aria-hidden="true"
													stroke="currentColor"
													class="w-4 h-4"
												>
													<path
														stroke-linecap="round"
														stroke-linejoin="round"
														d="M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0l3.181 3.183a8.25 8.25 0 0013.803-3.7M4.031 9.865a8.25 8.25 0 0113.803-3.7l3.181 3.182m0-4.991v4.99"
													/>
												</svg>
											</button>
										</Tooltip>
									{/if}

									{#if $user?.role === 'admin' || ($user?.permissions?.chat?.delete_message ?? true)}
										{#if siblings.length > 1}
											<Tooltip content={$i18n.t('Delete')} placement="bottom">
												<button
													type="button"
													aria-label={$i18n.t('Delete')}
													id="delete-response-button"
													class="{isLastMessage || ($settings?.highContrastMode ?? false)
														? 'visible'
														: 'invisible group-hover:visible'} p-1.5 hover:bg-black/5 dark:hover:bg-white/5 rounded-lg dark:hover:text-white hover:text-black transition"
													on:click={(e) => {
														if (e.shiftKey) {
															deleteMessageHandler();
														} else {
															showDeleteConfirm = true;
														}
													}}
												>
													<svg
														xmlns="http://www.w3.org/2000/svg"
														fill="none"
														viewBox="0 0 24 24"
														stroke-width="2"
														stroke="currentColor"
														aria-hidden="true"
														class="w-4 h-4"
													>
														<path
															stroke-linecap="round"
															stroke-linejoin="round"
															d="m14.74 9-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 0 1-2.244 2.077H8.084a2.25 2.25 0 0 1-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 0 0-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 0 1 3.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 0 0-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 0 0-7.5 0"
														/>
													</svg>
												</button>
											</Tooltip>
										{/if}
									{/if}
								{/if}
							{/if}
						{/if}
					</div>
				{/if}
			</div>
		</div>
	</div>
{/key}

<style>
	.buttons::-webkit-scrollbar {
		display: none; /* for Chrome, Safari and Opera */
	}

	.buttons {
		-ms-overflow-style: none; /* IE and Edge */
		scrollbar-width: none; /* Firefox */
	}
</style>
