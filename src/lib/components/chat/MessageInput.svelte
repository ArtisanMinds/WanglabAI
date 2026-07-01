<script lang="ts">
	import DOMPurify from 'dompurify';
	import { toast } from 'svelte-sonner';

	import { marked } from 'marked';
	import { v4 as uuidv4 } from 'uuid';
	import dayjs from '$lib/dayjs';
	import duration from 'dayjs/plugin/duration';
	import relativeTime from 'dayjs/plugin/relativeTime';

	dayjs.extend(duration);
	dayjs.extend(relativeTime);

	import { onMount, tick, getContext, createEventDispatcher } from 'svelte';

	import { createPicker } from '$lib/utils/google-drive-picker';
	import { pickAndDownloadFile } from '$lib/utils/onedrive-file-picker';

	const dispatch = createEventDispatcher();

	import {
		type Model,
		mobile,
		settings,
		models,
		config,
		tools,
		toolServers,
		terminalServers,
		user as _user,
		selectedTerminalId
	} from '$lib/stores';

	import {
		convertHeicToJpeg,
		compressImage,
		createMessagesList,
		extractCurlyBraceWords,
		extractInputVariables,
		getAge,
		getCurrentDateTime,
		getFormattedDate,
		getFormattedTime,
		getUserPosition,
		getUserTimezone,
		getWeekday
	} from '$lib/utils';
	import { uploadFile } from '$lib/apis/files';
	import { generateAutoCompletion } from '$lib/apis';
	import { getSessionUser } from '$lib/apis/auths';
	import { getTools } from '$lib/apis/tools';

	import { WEBUI_API_BASE_URL, PASTED_TEXT_CHARACTER_LIMIT } from '$lib/constants';

	import { createNoteHandler } from '../notes/utils';
	import { getSuggestionRenderer } from '../common/RichTextInput/suggestions';

	import InputMenu from './MessageInput/InputMenu.svelte';
	import VoiceRecording from './MessageInput/VoiceRecording.svelte';

	import ToolServersModal from './ToolServersModal.svelte';

	import RichTextInput from '../common/RichTextInput.svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import FileItem from '../common/FileItem.svelte';
	import Image from '../common/Image.svelte';
	import Spinner from '../common/Spinner.svelte';

	import XMark from '../icons/XMark.svelte';
	import GlobeAlt from '../icons/GlobeAlt.svelte';
	import Wrench from '../icons/Wrench.svelte';
	import Sparkles from '../icons/Sparkles.svelte';

	import InputVariablesModal from './MessageInput/InputVariablesModal.svelte';
	import Cloud from '../icons/Cloud.svelte';
	import IntegrationsMenu from './MessageInput/IntegrationsMenu.svelte';
	import TerminalMenu from './MessageInput/TerminalMenu.svelte';
	import ThinkingModeSelector from './MessageInput/ThinkingModeSelector.svelte';
	import TokenArc from './MessageInput/TokenArc.svelte';
	import Component from '../icons/Component.svelte';
	import PlusAlt from '../icons/PlusAlt.svelte';
	import {
		estimateFileTokens,
		estimateTokens,
		getAttachmentContentType,
		isImageAttachment
	} from '$lib/utils/tokenEstimation';
	import { getContextLimits, fetchContextLimits } from '$lib/stores/contextLimits';

	import CommandSuggestionList from './MessageInput/CommandSuggestionList.svelte';
	import Knobs from '../icons/Knobs.svelte';
	import ValvesModal from '../workspace/common/ValvesModal.svelte';
	import PageEdit from '../icons/PageEdit.svelte';
	import { goto } from '$app/navigation';
	import QueuedMessageItem from './MessageInput/QueuedMessageItem.svelte';

	const i18n = getContext('i18n');

	export let onUpload: (event: unknown) => void = () => {};
	export let onChange: (value: unknown) => void = () => {};

	export let createMessagePair: ((prompt: string) => void) | undefined;
	export let stopResponse: (() => void) | undefined;

	export let autoScroll = false;
	export let generating = false;

	// Derived: true when any file (including images) is not ready yet.
	$: uploadPending = files.some((f) =>
		['uploading', 'waiting', 'processing'].includes(f.status)
	);

	export let selectedModels: string[] = [''];

	let selectedModelIds = [];
	$: selectedModelIds = selectedModels;

	export let history;
	export let taskIds = null;

	export let prompt = '';
	export let files = [];
	export let chatFiles = [];

	export let selectedToolIds = [];
	export let selectedFilterIds = [];

	export let webSearchEnabled = false;
	export let codeInterpreterEnabled = false;

	type ThinkingMode =
		| 'flash'
		| 'chat'
		| 'instant'
		| 'think'
		| 'search'
		| 'low'
		| 'medium'
		| 'high'
		| 'xhigh'
		| 'max';
	const THINKING_ORDER: ThinkingMode[] = [
		'flash',
		'chat',
		'instant',
		'think',
		'search',
		'low',
		'medium',
		'high',
		'xhigh',
		'max'
	];
	const THINKING_ORDER_INDEX: Record<ThinkingMode, number> = {
		flash: 0,
		chat: 1,
		instant: 2,
		think: 3,
		search: 4,
		low: 5,
		medium: 6,
		high: 7,
		xhigh: 8,
		max: 8
	};

	export let reasoningEffort: ThinkingMode = 'instant';

	const normalizeThinkingMode = (value: unknown): ThinkingMode => {
		const v = String(value ?? '')
			.trim()
			.toLowerCase();

		if (v === 'none') return 'instant';
		if (v === 'xhigh') return 'max';
		if ((THINKING_ORDER as string[]).includes(v)) return v as ThinkingMode;
		return 'instant';
	};

	const resolveThinkingAlias = (value: ThinkingMode, allowed: ThinkingMode[]): ThinkingMode => {
		if (allowed.includes(value)) {
			return value;
		}

		if (value === 'max' && allowed.includes('xhigh')) return 'xhigh';
		if (value === 'xhigh' && allowed.includes('max')) return 'max';

		return value;
	};

	const sortThinkingModes = (modes: unknown[]): ThinkingMode[] => {
		const normalized = modes.map(normalizeThinkingMode);
		const unique = Array.from(new Set(normalized));
		return unique.sort((a, b) => THINKING_ORDER_INDEX[a] - THINKING_ORDER_INDEX[b]);
	};

	const clampThinkingMode = (desired: ThinkingMode, allowed: ThinkingMode[]) => {
		const resolvedDesired = resolveThinkingAlias(desired, allowed);
		if (allowed.includes(resolvedDesired)) {
			return resolvedDesired;
		}

		const desiredIdx = THINKING_ORDER_INDEX[resolvedDesired];
		let best: ThinkingMode | null = null;
		let bestIdx = -1;

		for (const opt of allowed) {
			const idx = THINKING_ORDER_INDEX[opt];
			if (idx <= desiredIdx && idx > bestIdx) {
				best = opt;
				bestIdx = idx;
			}
		}

		return (best ?? allowed[0] ?? 'instant') as ThinkingMode;
	};

	type ProviderAwareModel = Model & {
		thinking_modes?: unknown[];
		thinking_default?: unknown;
		has_user_valves?: boolean;
		info?: Model['info'] & {
			meta?: Model['info'] extends { meta?: infer M }
				? M & { thinking_modes?: unknown[]; thinking_default?: unknown }
				: { thinking_modes?: unknown[]; thinking_default?: unknown };
		};
	};

	const getThinkingModesFromModel = (model: ProviderAwareModel | null) =>
		sortThinkingModes(model?.thinking_modes ?? model?.info?.meta?.thinking_modes ?? []);

	const getThinkingDefaultFromModel = (model: ProviderAwareModel | null, options: ThinkingMode[]) =>
		normalizeThinkingMode(
			model?.thinking_default ?? model?.info?.meta?.thinking_default ?? options[0] ?? 'none'
		);

	const hasModelUserValves = (model: ProviderAwareModel | null) => Boolean(model?.has_user_valves);

	$: selectedThinkingModelId = selectedModelIds.length === 1 ? selectedModelIds[0] : null;
	$: selectedThinkingModel = selectedThinkingModelId
		? (($models.find((m) => m.id === selectedThinkingModelId) as ProviderAwareModel | undefined) ??
			null)
		: null;
	$: thinkingModesFromModel = getThinkingModesFromModel(selectedThinkingModel);

	$: thinkingOptions = thinkingModesFromModel;
	$: thinkingDefault = getThinkingDefaultFromModel(selectedThinkingModel, thinkingOptions);
	$: selectedThinkingModelHasUserValves = hasModelUserValves(selectedThinkingModel);

	$: if (thinkingOptions.length > 0) {
		reasoningEffort = resolveThinkingAlias(normalizeThinkingMode(reasoningEffort), thinkingOptions);
		if (!thinkingOptions.includes(reasoningEffort)) {
			reasoningEffort = clampThinkingMode(reasoningEffort, thinkingOptions);
		}
	}

	let showTerminalMenu = false;

	export let messageQueue: { id: string; prompt: string; files: unknown[] }[] = [];
	export let onQueueSendNow: (id: string) => void = () => {};
	export let onQueueEdit: (id: string) => void = () => {};
	export let onQueueDelete: (id: string) => void = () => {};

	let inputContent = null;

	let showInputVariablesModal = false;
	let inputVariablesModalCallback: (variableValues: Record<string, string>) => void = () => {};
	let inputVariables: Record<string, string> = {};
	let inputVariableValues: Record<string, string> = {};

	let showValvesModal = false;
	let selectedValvesType = 'tool'; // 'tool' or 'function'
	let selectedValvesItemId = null;
	let integrationsMenuCloseOnOutsideClick = true;
	$: trimmedPrompt = String(prompt ?? '').trim();
	$: hasPromptText = trimmedPrompt.length > 0;
	$: canSubmitMessage = hasPromptText && !uploadPending;

	const dispatchSubmitIfAllowed = () => {
		if (hasPromptText) {
			dispatch('submit', prompt);
		}
	};

	$: if (!showValvesModal) {
		integrationsMenuCloseOnOutsideClick = true;
	}

	$: onChange({
		prompt,
		files: files
			.filter((file) => file.type !== 'image')
			.map((file) => {
				return {
					...file,
					user: undefined,
					access_grants: undefined
				};
			}),
		selectedToolIds,
		selectedFilterIds,
		webSearchEnabled,
		codeInterpreterEnabled
	});

	$: currentModelId = selectedModelIds?.[0] ?? '';
	$: contextLimits = getContextLimits(currentModelId);
	let _fetchingModelId = '';
	$: if (currentModelId) {
		const modelId = currentModelId;
		_fetchingModelId = modelId;
		fetchContextLimits(localStorage.token, modelId).then((limits) => {
			// Guard against stale responses from a slower request
			if (_fetchingModelId === modelId) {
				contextLimits = limits;
			}
		});
	}
	const fileTokenCache = new WeakMap<object, { key: string; tokens: number }>();
	const messageTokenCache = new WeakMap<
		object,
		{
			content: unknown;
			imageAttachmentKey: string;
			tokens: number;
		}
	>();
	$: promptTokens = estimateTokens(prompt);
	function _estimateFileTokens(f: Record<string, unknown> | null | undefined): number {
		if (!f || typeof f !== 'object') {
			return estimateFileTokens(f);
		}

		const content = f?.file?.data?.content ?? f?.content ?? '';
		const contentSize =
			typeof content === 'string' ? content.length : Array.isArray(content) ? content.length : 0;
		const cacheKey = [
			f?.id ?? f?.itemId ?? f?.url ?? '',
			f?.type ?? '',
			getAttachmentContentType(f),
			Number(f?.file?.data?.estimated_tokens ?? f?.estimated_tokens ?? 0),
			contentSize
		].join('|');

		const cached = fileTokenCache.get(f);
		if (!cached || cached.key !== cacheKey) {
			const tokens = estimateFileTokens(f);
			fileTokenCache.set(f, { key: cacheKey, tokens });
			f._estimatedTokens = tokens;
			return tokens;
		}

		f._estimatedTokens = cached.tokens;
		return cached.tokens;
	}
	function _estimateMessageTokens(msg: Record<string, unknown> | null | undefined): number {
		if (!msg || typeof msg !== 'object') {
			return estimateTokens(msg?.content ?? '');
		}

		const content = msg?.merged?.content ?? msg?.content ?? '';
		const hasEmbeddedImageParts =
			Array.isArray(content) && content.some((part) => part?.type === 'image_url');
		const imageFiles =
			hasEmbeddedImageParts || !Array.isArray(msg?.files)
				? []
				: msg.files.filter((file) => isImageAttachment(file));
		const imageFileTokens = imageFiles.map((file) => _estimateFileTokens(file));
		const imageAttachmentKey = imageFiles
			.map(
				(file, index) =>
					`${file?.id ?? file?.itemId ?? file?.url ?? file?.name ?? ''}:${imageFileTokens[index]}`
			)
			.join('|');

		const cached = messageTokenCache.get(msg);
		if (cached && cached.content === content && cached.imageAttachmentKey === imageAttachmentKey) {
			msg._estimatedTokens = cached.tokens;
			return cached.tokens;
		}

		const tokens = estimateTokens(content) + imageFileTokens.reduce((sum, t) => sum + t, 0);

		messageTokenCache.set(msg, {
			content,
			imageAttachmentKey,
			tokens
		});
		msg._estimatedTokens = tokens;
		return tokens;
	}
	$: fileTokensList = files.map(_estimateFileTokens);
	$: fileTokens = fileTokensList.reduce((sum, t) => sum + t, 0);
	$: chatFileTokensList = chatFiles.map(_estimateFileTokens);
	$: chatFileTokens = chatFileTokensList.reduce((sum, t) => sum + t, 0);
	$: historyTokens = (() => {
		if (!history?.currentId || !history?.messages) return 0;
		let tokens = 0;
		let id = history.currentId;
		while (id && history.messages[id]) {
			const msg = history.messages[id];
			tokens += _estimateMessageTokens(msg);
			id = msg.parentId;
		}
		return tokens;
	})();
	$: lastAssistantTokens = (() => {
		if (!history?.currentId || !history?.messages) return 0;
		let id = history.currentId;
		while (id && history.messages[id]) {
			const msg = history.messages[id];
			if (msg.role === 'assistant') {
				return _estimateMessageTokens(msg);
			}
			id = msg.parentId;
		}
		return 0;
	})();
	$: totalEstimatedTokens = isImageModel
		? promptTokens + lastAssistantTokens
		: promptTokens + fileTokens + chatFileTokens + historyTokens;
	$: overContextWarning = totalEstimatedTokens > contextLimits.max;

	const refreshFileItem = (fileItem: Record<string, unknown>, patch: Record<string, unknown> = {}) => {
		Object.assign(fileItem, patch);
		files = files;
	};

	const PROGRESS_UI_UPDATE_INTERVAL_MS = 500;

	const getProcessingStatus = (event: Record<string, unknown> | null | undefined) => {
		const phase = event?.phase;
		const status = event?.status;

		if (phase === 'waiting' || status === 'pending') {
			return 'waiting';
		}
		if (phase === 'failed' || status === 'failed') {
			return 'failed';
		}
		if (phase === 'completed' || status === 'completed') {
			return 'processing';
		}
		return 'processing';
	};

	const inputVariableHandler = async (text: string): Promise<string> => {
		inputVariables = extractInputVariables(text);

		// No variables? return the original text immediately.
		if (Object.keys(inputVariables).length === 0) {
			return text;
		}

		// Show modal and wait for the user's input.
		showInputVariablesModal = true;
		return await new Promise<string>((resolve) => {
			inputVariablesModalCallback = (variableValues) => {
				inputVariableValues = { ...inputVariableValues, ...variableValues };
				replaceVariables(inputVariableValues);
				showInputVariablesModal = false;
				resolve(text);
			};
		});
	};

	const textVariableHandler = async (text: string) => {
		if (text.includes('{{CLIPBOARD}}')) {
			const clipboardText = await navigator.clipboard.readText().catch(() => {
				toast.error($i18n.t('Failed to read clipboard contents'));
				return '{{CLIPBOARD}}';
			});

			const clipboardItems = await navigator.clipboard.read().catch((err) => {
				console.error('Failed to read clipboard items:', err);
				return [];
			});

			for (const item of clipboardItems) {
				for (const type of item.types) {
					if (type.startsWith('image/')) {
						const blob = await item.getType(type);
						const file = new File([blob], `clipboard-image.${type.split('/')[1]}`, {
							type: type
						});

						inputFilesHandler([file]);
					}
				}
			}

			text = text.replaceAll('{{CLIPBOARD}}', clipboardText.replaceAll('\r\n', '\n'));
		}

		if (text.includes('{{USER_LOCATION}}')) {
			let location;
			try {
				location = await getUserPosition();
			} catch {
				toast.error($i18n.t('Location access not allowed'));
				location = 'LOCATION_UNKNOWN';
			}
			text = text.replaceAll('{{USER_LOCATION}}', String(location));
		}

		const sessionUser = await getSessionUser(localStorage.token);

		if (text.includes('{{USER_NAME}}')) {
			const name = sessionUser?.name || 'User';
			text = text.replaceAll('{{USER_NAME}}', name);
		}

		if (text.includes('{{USER_EMAIL}}')) {
			const email = sessionUser?.email || '';

			if (email) {
				text = text.replaceAll('{{USER_EMAIL}}', email);
			}
		}

		if (text.includes('{{USER_BIO}}')) {
			const bio = sessionUser?.bio || '';

			if (bio) {
				text = text.replaceAll('{{USER_BIO}}', bio);
			}
		}

		if (text.includes('{{USER_GENDER}}')) {
			const gender = sessionUser?.gender || '';

			if (gender) {
				text = text.replaceAll('{{USER_GENDER}}', gender);
			}
		}

		if (text.includes('{{USER_BIRTH_DATE}}')) {
			const birthDate = sessionUser?.date_of_birth || '';

			if (birthDate) {
				text = text.replaceAll('{{USER_BIRTH_DATE}}', birthDate);
			}
		}

		if (text.includes('{{USER_AGE}}')) {
			const birthDate = sessionUser?.date_of_birth || '';

			if (birthDate) {
				// calculate age using date
				const age = getAge(birthDate);
				text = text.replaceAll('{{USER_AGE}}', age);
			}
		}

		if (text.includes('{{USER_LANGUAGE}}')) {
			const language = localStorage.getItem('locale') || 'en-US';
			text = text.replaceAll('{{USER_LANGUAGE}}', language);
		}

		if (text.includes('{{CURRENT_DATE}}')) {
			const date = getFormattedDate();
			text = text.replaceAll('{{CURRENT_DATE}}', date);
		}

		if (text.includes('{{CURRENT_TIME}}')) {
			const time = getFormattedTime();
			text = text.replaceAll('{{CURRENT_TIME}}', time);
		}

		if (text.includes('{{CURRENT_DATETIME}}')) {
			const dateTime = getCurrentDateTime();
			text = text.replaceAll('{{CURRENT_DATETIME}}', dateTime);
		}

		if (text.includes('{{CURRENT_TIMEZONE}}')) {
			const timezone = getUserTimezone();
			text = text.replaceAll('{{CURRENT_TIMEZONE}}', timezone);
		}

		if (text.includes('{{CURRENT_WEEKDAY}}')) {
			const weekday = getWeekday();
			text = text.replaceAll('{{CURRENT_WEEKDAY}}', weekday);
		}

		return text;
	};

	const replaceVariables = (variables: Record<string, string>) => {
		const chatInput = document.getElementById('chat-input');

		if (chatInput) {
			chatInputElement.replaceVariables(variables);
			chatInputElement.focus();
		}
	};

	export const setText = async (text?: string, cb?: (text: string) => void) => {
		const chatInput = document.getElementById('chat-input');

		if (chatInput) {
			if (text !== '') {
				text = await textVariableHandler(text || '');
			}

			chatInputElement?.setText(text);
			chatInputElement?.focus();

			if (text !== '') {
				text = await inputVariableHandler(text);
			}

			await tick();
			if (cb) await cb(text);
		}
	};

	const getCommand = () => {
		const chatInput = document.getElementById('chat-input');
		let word = '';

		if (chatInput) {
			word = chatInputElement?.getWordAtDocPos();
		}

		return word;
	};

	const replaceCommandWithText = (text) => {
		const chatInput = document.getElementById('chat-input');
		if (!chatInput) return;

		chatInputElement?.replaceCommandWithText(text);
	};

	const insertTextAtCursor = async (text: string) => {
		const chatInput = document.getElementById('chat-input');
		if (!chatInput) return;

		text = await textVariableHandler(text);

		if (command) {
			replaceCommandWithText(text);
		} else {
			chatInputElement?.insertContent(text);
		}

		await tick();
		text = await inputVariableHandler(text);
		await tick();

		const chatInputContainer = document.getElementById('chat-input-container');
		if (chatInputContainer) {
			chatInputContainer.scrollTop = chatInputContainer.scrollHeight;
		}

		await tick();
		if (chatInput) {
			chatInput.focus();
			chatInput.dispatchEvent(new Event('input'));

			const words = extractCurlyBraceWords(prompt);

			if (words.length > 0) {
				await tick();
			} else {
				chatInput.scrollTop = chatInput.scrollHeight;
			}
		}
	};

	let command = '';
	export let showCommands = false;
	$: showCommands =
		['/', '#', '@', '$'].includes(command?.charAt(0)) || '\\#' === command?.slice(0, 2);
	let suggestions = null;

	let showTools = false;

	let loaded = false;
	let recording = false;

	let isComposing = false;
	// Safari has a bug where compositionend is not triggered correctly #16615
	// when using the virtual keyboard on iOS.
	let compositionEndedAt = -2e8;
	const isSafari = /^((?!chrome|android).)*safari/i.test(navigator.userAgent);
	function inOrNearComposition(event: Event) {
		if (isComposing) {
			return true;
		}
		// See https://www.stum.de/2016/06/24/handling-ime-events-in-javascript/.
		// On Japanese input method editors (IMEs), the Enter key is used to confirm character
		// selection. On Safari, when Enter is pressed, compositionend and keydown events are
		// emitted. The keydown event triggers newline insertion, which we don't want.
		// This method returns true if the keydown event should be ignored.
		// We only ignore it once, as pressing Enter a second time *should* insert a newline.
		// Furthermore, the keydown event timestamp must be close to the compositionEndedAt timestamp.
		// This guards against the case where compositionend is triggered without the keyboard
		// (e.g. character confirmation may be done with the mouse), and keydown is triggered
		// afterwards- we wouldn't want to ignore the keydown event in this case.
		if (isSafari && Math.abs(event.timeStamp - compositionEndedAt) < 500) {
			compositionEndedAt = -2e8;
			return true;
		}
		return false;
	}

	let chatInputElement;

	let filesInputElement;

	let inputFiles;

	let inputExpanded = false;
	let inputResizeShouldFollow = false;

	const setInputExpanded = (value: boolean) => {
		inputResizeShouldFollow = autoScroll;
		inputExpanded = value;
		dispatch('inputResize', { follow: inputResizeShouldFollow, phase: 'start' });
	};

	const handleInputTransitionEnd = (event: TransitionEvent) => {
		if (event.target !== event.currentTarget) return;
		if (!['max-height', 'min-height'].includes(event.propertyName)) return;
		dispatch('inputResize', { follow: inputResizeShouldFollow, phase: 'end' });
	};

	export let dragged = false;
	let shiftKey = false;

	export let placeholder = '';

	let activeSelectedModels = [];
	$: activeSelectedModels = selectedModels;

	let visionCapableModels = [];
	$: visionCapableModels = activeSelectedModels.filter(
		(model) => $models.find((m) => m.id === model)?.info?.meta?.capabilities?.vision ?? true
	);

	let fileUploadCapableModels = [];
	$: fileUploadCapableModels = activeSelectedModels.filter(
		(model) => $models.find((m) => m.id === model)?.info?.meta?.capabilities?.file_upload ?? true
	);

	$: isImageModel = activeSelectedModels.some(
		(model) => $models.find((m) => m.id === model)?.info?.meta?.capabilities?.is_image_model
	);

	let webSearchCapableModels = [];
	$: webSearchCapableModels = activeSelectedModels.filter(
		(model) => $models.find((m) => m.id === model)?.info?.meta?.capabilities?.web_search ?? true
	);

	let codeInterpreterCapableModels = [];
	$: codeInterpreterCapableModels = activeSelectedModels.filter(
		(model) =>
			$models.find((m) => m.id === model)?.info?.meta?.capabilities?.code_interpreter ?? true
	);

	let toggleFilters = [];
	$: toggleFilters = activeSelectedModels
		.map((id) => ($models.find((model) => model.id === id) || {})?.filters ?? [])
		.reduce((acc, filters) => acc.filter((f1) => filters.some((f2) => f2.id === f1.id)));

	let showToolsButton = false;
	$: showToolsButton = ($tools ?? []).length > 0 || ($toolServers ?? []).length > 0;

	let showWebSearchButton = false;
	$: showWebSearchButton =
		activeSelectedModels.length === webSearchCapableModels.length &&
		$config?.features?.enable_web_search &&
		($_user.role === 'admin' || $_user?.permissions?.features?.web_search);

	let showCodeInterpreterButton = false;
	$: showCodeInterpreterButton =
		!$selectedTerminalId &&
		activeSelectedModels.length === codeInterpreterCapableModels.length &&
		$config?.features?.enable_code_interpreter &&
		($_user.role === 'admin' || $_user?.permissions?.features?.code_interpreter);

	// Disable code interpreter when terminal is active (mutually exclusive)
	$: if ($selectedTerminalId && codeInterpreterEnabled) {
		codeInterpreterEnabled = false;
	}

	const scrollToBottom = () => {
		const element = document.getElementById('messages-container');
		element.scrollTo({
			top: element.scrollHeight,
			behavior: 'smooth'
		});
	};

	const screenCaptureHandler = async () => {
		try {
			// Request screen media
			const mediaStream = await navigator.mediaDevices.getDisplayMedia({
				video: { cursor: 'never' },
				audio: false
			});
			// Once the user selects a screen, temporarily create a video element
			const video = document.createElement('video');
			video.srcObject = mediaStream;
			// Ensure the video loads without affecting user experience or tab switching
			await video.play();
			// Set up the canvas to match the video dimensions
			const canvas = document.createElement('canvas');
			canvas.width = video.videoWidth;
			canvas.height = video.videoHeight;
			// Grab a single frame from the video stream using the canvas
			const context = canvas.getContext('2d');
			context.drawImage(video, 0, 0, canvas.width, canvas.height);
			// Stop all video tracks (stop screen sharing) after capturing the image
			mediaStream.getTracks().forEach((track) => track.stop());

			// bring back focus to this current tab, so that the user can see the screen capture
			window.focus();

			// Convert the canvas to a Base64 image URL
			const imageUrl = canvas.toDataURL('image/png');
			const blob = await (await fetch(imageUrl)).blob();
			const file = new File([blob], `screen-capture-${Date.now()}.png`, { type: 'image/png' });
			inputFilesHandler([file]);
			// Clean memory: Clear video srcObject
			video.srcObject = null;
		} catch (error) {
			// Handle any errors (e.g., user cancels screen sharing)
			console.error('Error capturing screen:', error);
		}
	};

	const uploadFileHandler = async (file, process = true, itemData = {}) => {
		const isImageFile = file?.type?.startsWith('image/');

		if (!isImageFile) {
			if ($_user?.role !== 'admin' && !($_user?.permissions?.chat?.file_upload ?? true)) {
				toast.error($i18n.t('You do not have permission to upload files.'));
				return null;
			}

			if (fileUploadCapableModels.length !== activeSelectedModels.length) {
				toast.error($i18n.t('Model(s) do not support file upload'));
				return null;
			}
		} else if (visionCapableModels.length === 0) {
			toast.error($i18n.t('Selected model(s) do not support image inputs'));
			return null;
		}

		const tempItemId = uuidv4();
		const fileItem = {
			type: 'file',
			file: '',
			id: null,
			url: '',
			name: file.name,
			collection_name: '',
			content_type: '',
			status: 'uploading',
			size: file.size,
			error: '',
			itemId: tempItemId,
			progress: {
				phase: 'uploading',
				uploadLoaded: 0,
				uploadTotal: file.size,
				uploadPercent: 0,
				processPercent: 0,
				completedPages: 0,
				totalPages: 0,
				queuedAhead: null
			},
			...itemData
		};

		if (fileItem.size == 0) {
			toast.error($i18n.t('You cannot upload an empty file.'));
			return null;
		}

			files = [...files, fileItem];

			try {
				let lastUploadProgressUpdateAt = 0;
				let lastProcessProgressUpdateAt = 0;
				let lastProcessPhase = 'uploading';

				// If the file is an audio file, provide the language for STT.
				let metadata = null;
				if (
				(file.type.startsWith('audio/') || file.type.startsWith('video/')) &&
				$settings?.audio?.stt?.language
			) {
				metadata = {
					language: $settings?.audio?.stt?.language
				};
			}

			// During the file upload, file content is automatically extracted.
			const uploadedFile = await uploadFile(localStorage.token, file, metadata, process, {
				onUploadProgress: ({ loaded, total, percent }) => {
					const now = Date.now();
					const forceUpdate = percent >= 100 || (total > 0 && loaded >= total);
					if (
						!forceUpdate &&
						now - lastUploadProgressUpdateAt < PROGRESS_UI_UPDATE_INTERVAL_MS
					) {
						return;
					}
					lastUploadProgressUpdateAt = now;

					refreshFileItem(fileItem, {
						status: 'uploading',
						progress: {
							...(fileItem.progress ?? {}),
							phase: 'uploading',
							uploadLoaded: loaded,
							uploadTotal: total || file.size,
							uploadPercent: percent
						}
					});
				},
				onProcessProgress: (event) => {
					const status = getProcessingStatus(event);
					const phase = `${event?.phase ?? (status === 'waiting' ? 'waiting' : 'processing')}`;
					const processPercent = Number(event?.progress ?? 0);
					const now = Date.now();
					const forceUpdate =
						phase !== lastProcessPhase ||
						status === 'failed' ||
						event?.status === 'completed' ||
						processPercent >= 100;

					if (
						!forceUpdate &&
						now - lastProcessProgressUpdateAt < PROGRESS_UI_UPDATE_INTERVAL_MS
					) {
						return;
					}
					lastProcessPhase = phase;
					lastProcessProgressUpdateAt = now;

					refreshFileItem(fileItem, {
						status,
						progress: {
							...(fileItem.progress ?? {}),
							phase,
							uploadLoaded: file.size,
							uploadTotal: file.size,
							uploadPercent: 100,
							processPercent,
							completedPages: Number(event?.completed_pages ?? 0),
							totalPages: Number(event?.total_pages ?? 0),
							queuedAhead: event?.queued_ahead ?? null
						}
					});
				}
			});

			if (uploadedFile) {
				if (uploadedFile.error) {
					console.warn('File upload warning:', uploadedFile.error);
					toast.warning(uploadedFile.error);
				}

				fileItem.status = 'uploaded';
				fileItem.progress = {
					...(fileItem.progress ?? {}),
					phase: 'completed',
					uploadLoaded: file.size,
					uploadTotal: file.size,
					uploadPercent: 100,
					processPercent: 100
				};
				fileItem.file = uploadedFile;
				fileItem.id = uploadedFile.id;
				fileItem.collection_name =
					uploadedFile?.meta?.collection_name || uploadedFile?.collection_name;
				fileItem.content_type = uploadedFile.meta?.content_type || uploadedFile.content_type;
				fileItem.url = `${uploadedFile.id}`;

				files = files;
			} else {
				files = files.filter((item) => item?.itemId !== tempItemId);
			}
		} catch (e) {
			toast.error(`${e}`);
			files = files.filter((item) => item?.itemId !== tempItemId);
		}
	};

	const inputFilesHandler = async (inputFiles) => {
		if (
			($config?.file?.max_count ?? null) !== null &&
			files.length + inputFiles.length > $config?.file?.max_count
		) {
			toast.error(
				$i18n.t(`You can only chat with a maximum of {{maxCount}} file(s) at a time.`, {
					maxCount: $config?.file?.max_count
				})
			);
			return;
		}

		inputFiles.forEach(async (file) => {
			if (
				($config?.file?.max_size ?? null) !== null &&
				file.size > ($config?.file?.max_size ?? 0) * 1024 * 1024
			) {
				toast.error(
					$i18n.t(`File size should not exceed {{maxSize}} MB.`, {
						maxSize: $config?.file?.max_size
					})
				);
				return;
			}

			if (file['type'].startsWith('image/')) {
				if (visionCapableModels.length === 0) {
					toast.error($i18n.t('Selected model(s) do not support image inputs'));
					return;
				}

				const compressImageHandler = async (imageUrl, settings = {}, config = {}) => {
					// Quick shortcut so we don’t do unnecessary work.
					const settingsCompression = settings?.imageCompression ?? false;
					const configWidth = config?.file?.image_compression?.width ?? null;
					const configHeight = config?.file?.image_compression?.height ?? null;

					// If neither settings nor config wants compression, return original URL.
					if (!settingsCompression && !configWidth && !configHeight) {
						return imageUrl;
					}

					// Default to null (no compression unless set)
					let width = null;
					let height = null;

					// If user/settings want compression, pick their preferred size.
					if (settingsCompression) {
						width = settings?.imageCompressionSize?.width ?? null;
						height = settings?.imageCompressionSize?.height ?? null;
					}

					// Apply config limits as an upper bound if any
					if (configWidth && (width === null || width > configWidth)) {
						width = configWidth;
					}
					if (configHeight && (height === null || height > configHeight)) {
						height = configHeight;
					}

					// Do the compression if required
					if (width || height) {
						return await compressImage(imageUrl, width, height);
					}
					return imageUrl;
				};

				let reader = new FileReader();

				reader.onload = async (event) => {
					let imageUrl = event.target.result;

					// Compress the image if settings or config require it
					imageUrl = await compressImageHandler(imageUrl, $settings, $config);

					const blob = await (await fetch(imageUrl)).blob();
					const compressedFile = new File([blob], file.name, { type: file.type });

					uploadFileHandler(compressedFile, false);
				};

				reader.readAsDataURL(file['type'] === 'image/heic' ? await convertHeicToJpeg(file) : file);
			} else {
				uploadFileHandler(file);
			}
		});
	};

	const createNote = async () => {
		if (inputContent?.md.trim() === '' && inputContent?.html.trim() === '') {
			toast.error($i18n.t('Cannot create an empty note.'));
			return;
		}

		const res = await createNoteHandler(
			dayjs().format('YYYY-MM-DD'),
			inputContent?.md,
			inputContent?.html
		);

		if (res) {
			// Clear the input content saved in session storage.
			sessionStorage.removeItem('chat-input');
			goto(`/notes/${res.id}`);
		}
	};

	const onDragOver = (e: DragEvent) => {
		e.preventDefault();

		// Check if a file is being dragged.
		if (e.dataTransfer?.types?.includes('Files')) {
			dragged = true;
		} else {
			dragged = false;
		}
	};

	const onDragLeave = (e: DragEvent) => {
		if ((e.currentTarget as HTMLElement)?.contains(e.relatedTarget as Node)) {
			return;
		}
		dragged = false;
	};

	const onDrop = async (e: DragEvent) => {
		e.preventDefault();

		if (e.dataTransfer?.files) {
			const inputFiles = Array.from(e.dataTransfer?.files);
			if (inputFiles && inputFiles.length > 0) {
				inputFilesHandler(inputFiles);
			}
		}

		dragged = false;
	};

	const onKeyDown = (e: KeyboardEvent) => {
		if (e.key === 'Shift') {
			shiftKey = true;
		}

		// Cmd/Ctrl+Shift+L to toggle dictation
		if (e.key.toLowerCase() === 'l' && (e.metaKey || e.ctrlKey) && e.shiftKey) {
			e.preventDefault();
			if (recording) {
				// Confirm and stop recording
				document.getElementById('confirm-recording-button')?.click();
			} else {
				// Start recording (same logic as voice-input-button click)
				document.getElementById('voice-input-button')?.click();
			}
			return;
		}

		if (e.key === 'Escape') {
			dragged = false;
		}
	};

	const onKeyUp = (e: KeyboardEvent) => {
		if (e.key === 'Shift') {
			shiftKey = false;
		}
	};

	const onFocus = () => {};

	const onBlur = () => {
		shiftKey = false;
	};

	onMount(() => {
		suggestions = [
			{
				char: '@',
				render: getSuggestionRenderer(CommandSuggestionList, {
					i18n,
					onSelect: (e) => {
						const { type, data } = e;

						document.getElementById('chat-input')?.focus();
					},

					insertTextHandler: insertTextAtCursor,
					onUpload: (e) => {
						const { type, data } = e;

						if (type === 'file') {
							if (files.find((f) => f.id === data.id)) {
								return;
							}
							files = [
								...files,
								{
									...data,
									status: 'processed'
								}
							];
						} else {
							onUpload(e);
						}
					}
				})
			},
			{
				char: '/',
				render: getSuggestionRenderer(CommandSuggestionList, {
					i18n,
					onSelect: (e) => {
						const { type, data } = e;

						document.getElementById('chat-input')?.focus();
					},

					insertTextHandler: insertTextAtCursor,
					onUpload: (e) => {
						const { type, data } = e;

						if (type === 'file') {
							if (files.find((f) => f.id === data.id)) {
								return;
							}
							files = [
								...files,
								{
									...data,
									status: 'processed'
								}
							];
						} else {
							onUpload(e);
						}
					}
				})
			},
			{
				char: '#',
				render: getSuggestionRenderer(CommandSuggestionList, {
					i18n,
					onSelect: (e) => {
						const { type, data } = e;

						document.getElementById('chat-input')?.focus();
					},

					insertTextHandler: insertTextAtCursor,
					onUpload: (e) => {
						const { type, data } = e;

						if (type === 'file') {
							if (files.find((f) => f.id === data.id)) {
								return;
							}
							files = [
								...files,
								{
									...data,
									status: 'processed'
								}
							];
						} else {
							onUpload(e);
						}
					}
				})
			},
			{
				char: '$',
				render: getSuggestionRenderer(CommandSuggestionList, {
					i18n,
					onSelect: () => {
						document.getElementById('chat-input')?.focus();
					},

					insertTextHandler: insertTextAtCursor,
					onUpload: () => {}
				})
			}
		];
		loaded = true;

		window.setTimeout(() => {
			const chatInput = document.getElementById('chat-input');
			chatInput?.focus();
		}, 0);

		window.addEventListener('keydown', onKeyDown);
		window.addEventListener('keyup', onKeyUp);

		window.addEventListener('focus', onFocus);
		window.addEventListener('blur', onBlur);

		let isDestroyed = false;
		let dropzoneElement: HTMLElement | null = null;
		const initialize = async () => {
			await tick();
			if (isDestroyed) return;

			dropzoneElement = document.getElementById('chat-pane');
			if (dropzoneElement) {
				dropzoneElement.addEventListener('dragover', onDragOver);
				dropzoneElement.addEventListener('drop', onDrop);
				dropzoneElement.addEventListener('dragleave', onDragLeave);
			}

			tools.set(await getTools(localStorage.token));
		};
		initialize();

		return () => {
			isDestroyed = true;

			window.removeEventListener('keydown', onKeyDown);
			window.removeEventListener('keyup', onKeyUp);

			window.removeEventListener('focus', onFocus);
			window.removeEventListener('blur', onBlur);

			if (dropzoneElement) {
				dropzoneElement.removeEventListener('dragover', onDragOver);
				dropzoneElement.removeEventListener('drop', onDrop);
				dropzoneElement.removeEventListener('dragleave', onDragLeave);
			}
		};
	});
</script>

<ToolServersModal bind:show={showTools} {selectedToolIds} />

<InputVariablesModal
	bind:show={showInputVariablesModal}
	variables={inputVariables}
	onSave={inputVariablesModalCallback}
/>

<ValvesModal
	bind:show={showValvesModal}
	userValves={true}
	type={selectedValvesType}
	id={selectedValvesItemId ?? null}
	on:save={async () => {
		await tick();
	}}
	on:close={() => {
		integrationsMenuCloseOnOutsideClick = true;
	}}
/>

{#if loaded}
	<div class="w-full font-primary">
		<div class=" mx-auto inset-x-0 bg-transparent flex justify-center">
			<div
				class="flex flex-col px-3 {($settings?.widescreenMode ?? null)
					? 'max-w-full'
					: 'max-w-6xl'} w-full"
			>
				<div class="relative">
					{#if autoScroll === false && history?.currentId}
						<div
							class=" absolute -top-12 left-0 right-0 flex justify-center z-30 pointer-events-none"
						>
							<button
								class=" bg-white border border-gray-100 dark:border-none dark:bg-white/20 p-1.5 rounded-full pointer-events-auto"
								type="button"
								aria-label="Scroll to bottom"
								on:click={() => {
									autoScroll = true;
									scrollToBottom();
								}}
							>
								<svg
									xmlns="http://www.w3.org/2000/svg"
									viewBox="0 0 20 20"
									fill="currentColor"
									class="w-5 h-5"
								>
									<path
										fill-rule="evenodd"
										d="M10 3a.75.75 0 01.75.75v10.638l3.96-4.158a.75.75 0 111.08 1.04l-5.25 5.5a.75.75 0 01-1.08 0l-5.25-5.5a.75.75 0 111.08-1.04l3.96 4.158V3.75A.75.75 0 0110 3z"
										clip-rule="evenodd"
									/>
								</svg>
							</button>
						</div>
					{/if}
				</div>
			</div>
		</div>

		<div class="bg-transparent">
			<div
				class="{($settings?.widescreenMode ?? null)
					? 'max-w-full'
					: 'max-w-6xl'} px-2.5 mx-auto inset-x-0"
			>
				<div class="">
					<input
						bind:this={filesInputElement}
						bind:files={inputFiles}
						type="file"
						hidden
						multiple
						on:change={async () => {
							if (inputFiles && inputFiles.length > 0) {
								const _inputFiles = Array.from(inputFiles);
								inputFilesHandler(_inputFiles);
							} else {
								toast.error($i18n.t(`File not found.`));
							}

							filesInputElement.value = '';
						}}
					/>

					<div class={recording ? '' : 'hidden'}>
						<VoiceRecording
							bind:recording
							onCancel={async () => {
								recording = false;

								await tick();
								document.getElementById('chat-input')?.focus();
							}}
							onConfirm={async (data) => {
								const { text } = data;

								recording = false;

								await tick();
								await insertTextAtCursor(`${text}`);
								await tick();
								document.getElementById('chat-input')?.focus();

								if ($settings?.speechAutoSend ?? false) {
									dispatchSubmitIfAllowed();
								}
							}}
						/>
					</div>
					<form
						class="w-full flex flex-col gap-1.5 {recording ? 'hidden' : ''}"
						on:submit|preventDefault={() => {
							dispatchSubmitIfAllowed();
						}}
					>
						<button
							id="generate-message-pair-button"
							class="hidden"
							type="button"
							aria-label="Generate message pair"
							on:click={() => createMessagePair(prompt)}
						></button>

						<!-- Queued messages display -->
						{#if messageQueue.length > 0}
							<div
								class="mb-1 mx-2 py-0.5 px-1.5 rounded-2xl bg-white dark:bg-gray-900/60 border border-gray-100 dark:border-gray-800/50 overflow-x-hidden overflow-y-auto max-h-[25vh]"
							>
								{#each messageQueue as queuedMessage (queuedMessage.id)}
									<QueuedMessageItem
										id={queuedMessage.id}
										content={queuedMessage.prompt}
										files={queuedMessage.files}
										onSendNow={onQueueSendNow}
										onEdit={onQueueEdit}
										onDelete={onQueueDelete}
									/>
								{/each}
							</div>
						{/if}

						<div
							id="message-input-container"
							class="flex-1 flex flex-col relative w-full shadow-lg rounded-3xl border border-gray-100/30 dark:border-gray-850/30 hover:border-gray-200 focus-within:border-gray-100 hover:dark:border-gray-800 focus-within:dark:border-gray-800 transition px-1 bg-white/5 dark:bg-gray-500/5 backdrop-blur-sm dark:text-gray-100"
							dir={$settings?.chatDirection ?? 'auto'}
						>

							{#if !inputExpanded}
								<!-- Collapsed: expand icon at top-right corner of input box -->
								<div class="absolute top-1.5 right-3 z-20">
									<div class="relative group">
										<button
											type="button"
											class="flex items-center justify-center w-4 h-4 rounded text-gray-300 dark:text-gray-600 hover:text-gray-500 dark:hover:text-gray-400 transition-all duration-200"
											aria-label={$i18n.t('Expand')}
											on:click={() => setInputExpanded(true)}
										>
											<svg class="w-[9px] h-[9px] group-hover:hidden" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="round">
												<path d="M 2 2 A 20 20 0 0 1 22 22" />
											</svg>
											<svg class="w-3 h-3 hidden group-hover:block" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
												<path d="M 13 3 H 21 V 11" />
												<path d="M 11 21 H 3 V 13" />
											</svg>
										</button>
										<div class="absolute right-0 top-full mt-2 px-1.5 py-0.5 text-xs rounded bg-gray-800 text-white dark:bg-gray-200 dark:text-gray-800 whitespace-nowrap opacity-0 group-hover:opacity-100 transition-opacity duration-200 pointer-events-none z-30">
											{$i18n.t('Expand')}
										</div>
									</div>
								</div>
							{:else}
								<!-- Expanded: isolated top bar with hint + collapse icon -->
								<div class="flex justify-end items-center pr-3.5 pt-1 pb-0.5 gap-1.5 shrink-0">
									<span class="text-[11px] leading-none text-gray-400 dark:text-gray-500 select-none">
										{$i18n.t('{{key}} for new line', { key: $settings?.ctrlEnterToSend ? 'Enter' : 'Shift+Enter' })}
									</span>
									<div class="relative group">
										<button
											type="button"
											class="flex items-center justify-center w-4 h-4 rounded text-gray-300 dark:text-gray-600 hover:text-gray-500 dark:hover:text-gray-400 transition-all duration-200"
											aria-label={$i18n.t('Collapse')}
											on:click={() => setInputExpanded(false)}
										>
											<svg class="w-3 h-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
												<path d="M 21 10 H 14 V 3" />
												<path d="M 3 14 H 10 V 21" />
											</svg>
										</button>
										<div class="absolute right-0 top-full mt-2 px-1.5 py-0.5 text-xs rounded bg-gray-800 text-white dark:bg-gray-200 dark:text-gray-800 whitespace-nowrap opacity-0 group-hover:opacity-100 transition-opacity duration-200 pointer-events-none z-30">
											{$i18n.t('Collapse')}
										</div>
									</div>
								</div>
							{/if}

							{#if files.length > 0}
								<div
									class="mx-2 mt-2.5 pb-1.5 flex items-center flex-wrap gap-2"
									dir={$settings?.chatDirection ?? 'auto'}
								>
									{#each files as file, fileIdx}
										{#if file.type === 'image' || (file?.content_type ?? '').startsWith('image/')}
											{@const fileUrl =
												file.url.startsWith('data') || file.url.startsWith('http')
													? file.url
													: `${WEBUI_API_BASE_URL}/files/${file.url}${file?.content_type ? '/content' : ''}`}
											<div class=" relative group">
												<div class="relative flex items-center">
													<Image
														src={fileUrl}
														alt=""
														imageClassName=" size-10 rounded-xl object-cover"
													/>
													{#if selectedModels.length !== visionCapableModels.length}
														<Tooltip
															className=" absolute top-1 left-1"
															content={$i18n.t('{{ models }}', {
																models: [...selectedModels]
																	.filter((id) => !visionCapableModels.includes(id))
																	.join(', ')
															})}
														>
															<svg
																xmlns="http://www.w3.org/2000/svg"
																viewBox="0 0 24 24"
																fill="currentColor"
																aria-hidden="true"
																class="size-4 fill-yellow-300"
															>
																<path
																	fill-rule="evenodd"
																	d="M9.401 3.003c1.155-2 4.043-2 5.197 0l7.355 12.748c1.154 2-.29 4.5-2.599 4.5H4.645c-2.309 0-3.752-2.5-2.598-4.5L9.4 3.003ZM12 8.25a.75.75 0 0 1 .75.75v3.75a.75.75 0 0 1-1.5 0V9a.75.75 0 0 1 .75-.75Zm0 8.25a.75.75 0 1 0 0-1.5.75.75 0 0 0 0 1.5Z"
																	clip-rule="evenodd"
																/>
															</svg>
														</Tooltip>
													{/if}
												</div>
												<div class=" absolute -top-1 -right-1">
													<button
														class=" bg-white text-black border border-white rounded-full {($settings?.highContrastMode ??
														false)
															? ''
															: 'outline-hidden focus:outline-hidden group-hover:visible invisible transition'}"
														type="button"
														aria-label={$i18n.t('Remove file')}
														on:click={() => {
															files.splice(fileIdx, 1);
															files = files;
														}}
													>
														<svg
															xmlns="http://www.w3.org/2000/svg"
															viewBox="0 0 20 20"
															fill="currentColor"
															aria-hidden="true"
															class="size-4"
														>
															<path
																d="M6.28 5.22a.75.75 0 00-1.06 1.06L8.94 10l-3.72 3.72a.75.75 0 101.06 1.06L10 11.06l3.72 3.72a.75.75 0 101.06-1.06L11.06 10l3.72-3.72a.75.75 0 00-1.06-1.06L10 8.94 6.28 5.22z"
															/>
														</svg>
													</button>
												</div>
											</div>
										{:else}
											<FileItem
												item={file}
												name={file.name}
												type={file.type}
												size={file?.size}
												estimatedTokens={file._estimatedTokens ?? 0}
												loading={['uploading', 'waiting', 'processing'].includes(file.status)}
												progress={file.progress}
												dismissible={true}
												edit={true}
												small={true}
												modal={['file', 'collection'].includes(file?.type)}
												on:dismiss={async () => {
													// Remove from UI state
													files.splice(fileIdx, 1);
													files = files;
												}}
												on:click={() => {}}
											/>
										{/if}
									{/each}
								</div>
							{/if}

							<div class="relative px-2.5 flex flex-col">
								<div
									class="{inputExpanded ? 'overflow-auto' : 'scrollbar-hidden overflow-auto'} rtl:text-right ltr:text-left bg-transparent dark:text-gray-100 outline-hidden w-full pb-1 px-1 resize-none transition-[min-height,max-height,padding] duration-300 ease-in-out {inputExpanded ? 'min-h-[400px] max-h-[400px]' : 'min-h-0 h-fit max-h-36'} {!inputExpanded && files.length === 0 ? 'pt-2.5' : ''}"
									id="chat-input-container"
									on:transitionend={handleInputTransitionEnd}
								>
									{#if suggestions}
										{#key $settings?.richTextInput ?? true}
											{#key $settings?.showFormattingToolbar ?? false}
												<RichTextInput
													bind:this={chatInputElement}
													id="chat-input"
													editable={true}
													onChange={(content) => {
														prompt = content.md;
														inputContent = content;
														command = getCommand();
													}}
													json={true}
													richText={$settings?.richTextInput ?? true}
													messageInput={true}
													showFormattingToolbar={$settings?.showFormattingToolbar ?? false}
													floatingMenuPlacement={'top-start'}
													insertPromptAsRichText={$settings?.insertPromptAsRichText ?? false}
													shiftEnter={!($settings?.ctrlEnterToSend ?? false) &&
														!$mobile &&
														!(
															'ontouchstart' in window ||
															navigator.maxTouchPoints > 0 ||
															navigator.msMaxTouchPoints > 0
														)}
													placeholder={placeholder ? placeholder : $i18n.t('Send a Message')}
													largeTextAsFile={($settings?.largeTextAsFile ?? false) && !shiftKey}
													autocomplete={$config?.features?.enable_autocomplete_generation &&
														($settings?.promptAutocomplete ?? false)}
													generateAutoCompletion={async (text) => {
														if (selectedModelIds.length === 0 || !selectedModelIds.at(0)) {
															toast.error($i18n.t('Please select a model first.'));
														}

														const res = await generateAutoCompletion(
															localStorage.token,
															selectedModelIds.at(0),
															text,
															history?.currentId
																? createMessagesList(history, history.currentId)
																: null
														).catch(() => {
															return null;
														});

														return res;
													}}
													{suggestions}
													oncompositionstart={() => (isComposing = true)}
													oncompositionend={(e) => {
														compositionEndedAt = e.timeStamp;
														isComposing = false;
													}}
													on:keydown={async (e) => {
														e = e.detail.event;

														const isCtrlPressed = e.ctrlKey || e.metaKey; // metaKey is for Cmd key on Mac
														const suggestionsContainerElement =
															document.getElementById('suggestions-container');

														if (e.key === 'Escape') {
															stopResponse();
														}

														if (prompt === '' && e.key == 'ArrowUp') {
															e.preventDefault();

															const userMessageElement = [
																...document.getElementsByClassName('user-message')
															]?.at(-1);

															if (userMessageElement) {
																userMessageElement.scrollIntoView({ block: 'center' });
																const editButton = [
																	...document.getElementsByClassName('edit-user-message-button')
																]?.at(-1);

																editButton?.click();
															}
														}

														if (!suggestionsContainerElement) {
															if (
																!$mobile ||
																!(
																	'ontouchstart' in window ||
																	navigator.maxTouchPoints > 0 ||
																	navigator.msMaxTouchPoints > 0
																)
															) {
																if (inOrNearComposition(e)) {
																	return;
																}

																// Uses keyCode '13' for Enter key for chinese/japanese keyboards.
																//
																// Depending on the user's settings, it will send the message
																// either when Enter is pressed or when Ctrl+Enter is pressed.
																const enterPressed =
																	($settings?.ctrlEnterToSend ?? false)
																		? (e.key === 'Enter' || e.keyCode === 13) && isCtrlPressed
																		: (e.key === 'Enter' || e.keyCode === 13) && !e.shiftKey;

																if (enterPressed) {
																	e.preventDefault();
																	dispatchSubmitIfAllowed();
																}
															}
														}

														if (e.key === 'Escape') {
															selectedToolIds = [];
															selectedFilterIds = [];

															webSearchEnabled = false;
															codeInterpreterEnabled = false;
														}
													}}
													on:paste={async (e) => {
														e = e.detail.event;

														const clipboardData = e.clipboardData || window.clipboardData;

														if (clipboardData && clipboardData.items) {
															for (const item of clipboardData.items) {
																if (item.type === 'text/plain') {
																	if (($settings?.largeTextAsFile ?? false) && !shiftKey) {
																		const text = clipboardData.getData('text/plain');

																		if (text.length > PASTED_TEXT_CHARACTER_LIMIT) {
																			e.preventDefault();
																			const blob = new Blob([text], { type: 'text/plain' });
																			const file = new File(
																				[blob],
																				`Pasted_Text_${Date.now()}.txt`,
																				{
																					type: 'text/plain'
																				}
																			);

																			await uploadFileHandler(file, true, { context: 'full' });
																		}
																	}
																} else {
																	const file = item.getAsFile();
																	if (file) {
																		await inputFilesHandler([file]);
																		e.preventDefault();
																	}
																}
															}
														}
													}}
												/>
											{/key}
										{/key}
									{/if}
								</div>
							</div>

							<div class=" flex justify-between mt-0.5 mb-2.5 mx-0.5 max-w-full" dir="ltr">
								<div class="ml-1 self-end flex items-center flex-1 max-w-[80%]">
									<InputMenu
										bind:files
										selectedModels={activeSelectedModels}
										{fileUploadCapableModels}
										{visionCapableModels}
										{screenCaptureHandler}
										{inputFilesHandler}
										uploadFilesHandler={() => {
											filesInputElement.accept =
												fileUploadCapableModels.length === activeSelectedModels.length &&
												($_user?.role === 'admin' ||
													($_user?.permissions?.chat?.file_upload ?? true))
													? ''
													: 'image/*';
											filesInputElement.click();
										}}
										uploadGoogleDriveHandler={async () => {
											try {
												const fileData = await createPicker();
												if (fileData) {
													const file = new File([fileData.blob], fileData.name, {
														type: fileData.blob.type
													});
													await uploadFileHandler(file);
												}
											} catch (error) {
												console.error('Google Drive Error:', error);
												toast.error(
													$i18n.t('Error accessing Google Drive: {{error}}', {
														error: error instanceof Error ? error.message : String(error)
													})
												);
											}
										}}
										uploadOneDriveHandler={async (authorityType) => {
											try {
												const fileData = await pickAndDownloadFile(authorityType);
												if (fileData) {
													const file = new File([fileData.blob], fileData.name, {
														type: fileData.blob.type || 'application/octet-stream'
													});
													await uploadFileHandler(file);
												}
											} catch (error) {
												console.error('OneDrive Error:', error);
											}
										}}
										{onUpload}
										onClose={async () => {
											await tick();

											const chatInput = document.getElementById('chat-input');
											chatInput?.focus();
										}}
									>
										<div
											id="input-menu-button"
											class="bg-transparent hover:bg-gray-100 text-gray-700 dark:text-white dark:hover:bg-gray-800 rounded-full size-8 flex justify-center items-center outline-hidden focus:outline-hidden"
										>
											<PlusAlt className="size-5.5" />
										</div>
									</InputMenu>

									{#if showWebSearchButton || showCodeInterpreterButton || showToolsButton || (toggleFilters && toggleFilters.length > 0)}
										<div
											class="flex self-center w-[1px] h-4 mx-1 bg-gray-200/50 dark:bg-gray-800/50"
										></div>

										<IntegrationsMenu
											selectedModels={selectedModels}
											{toggleFilters}
											{showWebSearchButton}
											{showCodeInterpreterButton}
											bind:selectedToolIds
											bind:selectedFilterIds
											bind:webSearchEnabled
											bind:codeInterpreterEnabled
											closeOnOutsideClick={integrationsMenuCloseOnOutsideClick}
											onShowValves={(e) => {
												const { type, id } = e;
												selectedValvesType = type;
												selectedValvesItemId = id;
												showValvesModal = true;
												integrationsMenuCloseOnOutsideClick = false;
											}}
											onClose={async () => {
												await tick();

												const chatInput = document.getElementById('chat-input');
												chatInput?.focus();
											}}
										>
											<div
												id="integration-menu-button"
												class="bg-transparent hover:bg-gray-100 text-gray-700 dark:text-white dark:hover:bg-gray-800 rounded-full size-8 flex justify-center items-center outline-hidden focus:outline-hidden"
											>
												<Component className="size-4.5" strokeWidth="1.5" />
											</div>
										</IntegrationsMenu>
									{/if}

									{#if selectedModelIds.length === 1}
										{#if thinkingOptions.length > 0}
											<div class="ml-1 flex gap-1.5">
												<ThinkingModeSelector
													bind:reasoningEffort
													options={thinkingOptions}
													modelId={selectedThinkingModelId}
													defaultOption={thinkingDefault}
												/>
											</div>
										{:else if selectedThinkingModelHasUserValves}
											<div class="ml-1 flex gap-1.5">
												<Tooltip content={$i18n.t('Valves')} placement="top">
													<button
														type="button"
														id="model-valves-button"
														class="bg-transparent hover:bg-gray-100 text-gray-700 dark:text-white dark:hover:bg-gray-800 rounded-full size-8 flex justify-center items-center outline-hidden focus:outline-hidden"
														on:click={() => {
															selectedValvesType = 'function';
															selectedValvesItemId = selectedModelIds[0]?.split('.')[0];
															showValvesModal = true;
														}}
													>
														<Knobs className="size-4" strokeWidth="1.5" />
													</button>
												</Tooltip>
											</div>
										{/if}
									{/if}

									<div class="ml-1 flex gap-1.5">
										{#if (selectedToolIds ?? []).length > 0}
											<Tooltip
												content={$i18n.t('{{COUNT}} Available Tools', {
													COUNT: (selectedToolIds ?? []).length
												})}
											>
												<button
													class="translate-y-[0.5px] px-1 flex gap-1 items-center text-gray-600 dark:text-gray-300 hover:text-gray-700 dark:hover:text-gray-200 rounded-lg self-center transition"
													aria-label="Available Tools"
													type="button"
													on:click={() => {
														showTools = !showTools;
													}}
												>
													<Wrench className="size-4" strokeWidth="1.75" />

													<span class="text-sm">
														{(selectedToolIds ?? []).length}
													</span>
												</button>
											</Tooltip>
										{/if}

										{#each selectedFilterIds as filterId}
											{@const filter = toggleFilters.find((f) => f.id === filterId)}
											{#if filter}
												<Tooltip content={filter?.name} placement="top">
													<button
														on:click|preventDefault={() => {
															selectedFilterIds = selectedFilterIds.filter((id) => id !== filterId);
														}}
														type="button"
														class="group p-[7px] flex gap-1.5 items-center text-sm rounded-full transition-colors duration-300 focus:outline-hidden max-w-full overflow-hidden {selectedFilterIds.includes(
															filterId
														)
															? 'text-sky-500 dark:text-sky-300 bg-sky-50 hover:bg-sky-100 dark:bg-sky-400/10 dark:hover:bg-sky-600/10 border border-sky-200/40 dark:border-sky-500/20'
															: 'bg-transparent text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 '} capitalize"
													>
														{#if filter?.icon}
															<div class="size-4 items-center flex justify-center">
																<img
																	src={filter.icon}
																	class="size-3.5 {filter.icon.includes('data:image/svg')
																		? 'dark:invert-[80%]'
																		: ''}"
																	style="fill: currentColor;"
																	alt={filter.name}
																/>
															</div>
														{:else}
															<Sparkles className="size-4" strokeWidth="1.75" />
														{/if}
														<div class="hidden group-hover:block">
															<XMark className="size-4" strokeWidth="1.75" />
														</div>
													</button>
												</Tooltip>
											{/if}
										{/each}

										{#if webSearchEnabled}
											<Tooltip content={$i18n.t('Web Search')} placement="top">
												<button
													on:click|preventDefault={() => (webSearchEnabled = !webSearchEnabled)}
													type="button"
													class="group p-[7px] flex gap-1.5 items-center text-sm rounded-full transition-colors duration-300 focus:outline-hidden max-w-full overflow-hidden {webSearchEnabled ||
													($settings?.webSearch ?? false) === 'always'
														? ' text-sky-500 dark:text-sky-300 bg-sky-50 hover:bg-sky-100 dark:bg-sky-400/10 dark:hover:bg-sky-600/10 border border-sky-200/40 dark:border-sky-500/20'
														: 'bg-transparent text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 '}"
												>
													<GlobeAlt className="size-4" strokeWidth="1.75" />
													<div class="hidden group-hover:block">
														<XMark className="size-4" strokeWidth="1.75" />
													</div>
												</button>
											</Tooltip>
										{/if}

										{#if codeInterpreterEnabled}
											<Tooltip content={$i18n.t('Code Interpreter')} placement="top">
												<button
													aria-label={codeInterpreterEnabled
														? $i18n.t('Disable Code Interpreter')
														: $i18n.t('Enable Code Interpreter')}
													aria-pressed={codeInterpreterEnabled}
													on:click|preventDefault={() =>
														(codeInterpreterEnabled = !codeInterpreterEnabled)}
													type="button"
													class=" group p-[7px] flex gap-1.5 items-center text-sm transition-colors duration-300 max-w-full overflow-hidden {codeInterpreterEnabled
														? ' text-sky-500 dark:text-sky-300 bg-sky-50 hover:bg-sky-100 dark:bg-sky-400/10 dark:hover:bg-sky-700/10 border border-sky-200/40 dark:border-sky-500/20'
														: 'bg-transparent text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 '} {($settings?.highContrastMode ??
													false)
														? 'm-1'
														: 'focus:outline-hidden rounded-full'}"
												>
													<Cloud className="size-3.5" strokeWidth="2" />

													<div class="hidden group-hover:block">
														<XMark className="size-4" strokeWidth="1.75" />
													</div>
												</button>
											</Tooltip>
										{/if}
									</div>
								</div>

								<div class="self-end flex space-x-1 mr-1 shrink-0 gap-[0.5px]">
									{#if (taskIds && taskIds.length > 0) || (history.currentId && history.messages[history.currentId]?.done != true) || generating}
										<div class=" flex items-center">
											<Tooltip content={$i18n.t('Stop')}>
												<button
													class="bg-white hover:bg-gray-100 text-gray-800 dark:bg-gray-700 dark:text-white dark:hover:bg-gray-800 transition rounded-full p-1.5"
													type="button"
													aria-label="Stop"
													on:click={() => {
														stopResponse();
													}}
												>
													<svg
														xmlns="http://www.w3.org/2000/svg"
														viewBox="0 0 24 24"
														fill="currentColor"
														class="size-5"
													>
														<path
															fill-rule="evenodd"
															d="M2.25 12c0-5.385 4.365-9.75 9.75-9.75s9.75 4.365 9.75 9.75-4.365 9.75-9.75 9.75S2.25 17.385 2.25 12zm6-2.438c0-.724.588-1.312 1.313-1.312h4.874c.725 0 1.313.588 1.313 1.313v4.874c0 .725-.588 1.313-1.313 1.313H9.564a1.312 1.312 0 01-1.313-1.313V9.564z"
															clip-rule="evenodd"
														/>
													</svg>
												</button>
											</Tooltip>
										</div>
									{:else}
										{#if hasPromptText && !history?.currentId && ($config?.features?.enable_notes ?? false) && ($_user?.role === 'admin' || ($_user?.permissions?.features?.notes ?? true))}
											<!-- {$i18n.t('Create Note')}  -->
											<Tooltip content={$i18n.t('Create note')} className=" flex items-center">
												<button
													id="create-note-button"
													class=" text-gray-600 dark:text-gray-300 hover:text-gray-700 dark:hover:text-gray-200 transition rounded-full p-1.5 self-center"
													type="button"
													on:click={() => {
														createNote();
													}}
												>
													<PageEdit className="size-4.5 translate-y-[0.5px]" />
												</button>
											</Tooltip>
										{/if}

										{#if !history?.currentId || history.messages[history.currentId]?.done == true}
											<!-- Terminal Server Selector -->
											{#if ($terminalServers ?? []).length > 0 || ($settings?.terminalServers ?? []).some((s) => s.url)}
												<TerminalMenu bind:show={showTerminalMenu} />
											{/if}

											<TokenArc
												usedTokens={totalEstimatedTokens}
												maxTokens={contextLimits.max}
												recommendedTokens={contextLimits.recommended}
											/>
										{/if}

										<div class=" flex items-center">
											<Tooltip
												content={overContextWarning
													? $i18n.t('context exceeds limit')
													: files.length > 0 && !hasPromptText
														? $i18n.t('Please enter a prompt to accompany your files')
														: uploadPending
															? $i18n.t('Waiting for upload...')
															: $i18n.t('Send message')}
											>
												<button
													id="send-message-button"
													class="{canSubmitMessage
														? 'bg-black text-white hover:bg-gray-900 dark:bg-white dark:text-black dark:hover:bg-gray-100 '
														: 'text-gray-400 bg-gray-200 dark:text-gray-600 dark:bg-gray-700 cursor-not-allowed'} transition rounded-full p-1.5 self-center"
													type="submit"
													disabled={!canSubmitMessage}
												>
													{#if uploadPending}
														<Spinner className="size-5" />
													{:else}
														<svg
															xmlns="http://www.w3.org/2000/svg"
															viewBox="0 0 16 16"
															fill="currentColor"
															class="size-5"
														>
															<path
																fill-rule="evenodd"
																d="M8 14a.75.75 0 0 1-.75-.75V4.56L4.03 7.78a.75.75 0 0 1-1.06-1.06l4.5-4.5a.75.75 0 0 1 1.06 0l4.5 4.5a.75.75 0 0 1-1.06 1.06L8.75 4.56v8.69A.75.75 0 0 1 8 14Z"
																clip-rule="evenodd"
															/>
														</svg>
													{/if}
												</button>
											</Tooltip>
										</div>
									{/if}
								</div>
							</div>
						</div>

						{#if $config?.license_metadata?.input_footer}
							<div class="text-xs text-gray-500 text-center marked">
								<!-- eslint-disable-next-line svelte/no-at-html-tags -->
								{@html DOMPurify.sanitize(marked($config?.license_metadata?.input_footer))}
							</div>
						{:else}
							<div class="mb-1"></div>
						{/if}
					</form>
				</div>
			</div>
		</div>
	</div>
{/if}
