<script lang="ts">
	import DOMPurify from 'dompurify';
	import { toast } from 'svelte-sonner';

	import { marked } from 'marked';
	import { v4 as uuidv4 } from 'uuid';

	import { onMount, tick, getContext, createEventDispatcher } from 'svelte';

	const dispatch = createEventDispatcher();

	import { type Model, mobile, settings, models, config } from '$lib/stores';

	import { convertHeicToJpeg, compressImage } from '$lib/utils';
	import { uploadFile } from '$lib/apis/files';

	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import { normalizePastedTextLimit } from '$lib/utils/pastedText';

	import InputMenu from './MessageInput/InputMenu.svelte';

	import RichTextInput from '../common/RichTextInput.svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import FileItem from '../common/FileItem.svelte';
	import Image from '../common/Image.svelte';
	import Spinner from '../common/Spinner.svelte';

	import PlusAlt from '../icons/PlusAlt.svelte';
	import QueuedMessageItem from './MessageInput/QueuedMessageItem.svelte';

	const i18n = getContext('i18n');

	export let onChange: (value: unknown) => void = () => {};

	export let createMessagePair: ((prompt: string) => void) | undefined;
	export let stopResponse: (() => void) | undefined;

	export let autoScroll = false;
	export let generating = false;

	// Derived: true when any file (including images) is not ready yet.
	$: uploadPending = files.some((f) => ['uploading', 'waiting', 'processing'].includes(f.status));

	export let selectedModels: string[] = [''];

	let selectedModelIds = [];
	$: selectedModelIds = selectedModels;

	export let history;
	export let taskIds = null;

	export let prompt = '';
	export let files = [];

	export let messageQueue: { id: string; prompt: string; files: unknown[] }[] = [];
	export let onQueueSendNow: (id: string) => void = () => {};
	export let onQueueEdit: (id: string) => void = () => {};
	export let onQueueDelete: (id: string) => void = () => {};

	$: trimmedPrompt = String(prompt ?? '').trim();
	$: hasPromptText = trimmedPrompt.length > 0;
	$: canSubmitMessage = (hasPromptText || files.length > 0) && !uploadPending;

	const dispatchSubmitIfAllowed = () => {
		if (canSubmitMessage) {
			dispatch('submit', prompt);
		}
	};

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
			})
	});

	const refreshFileItem = (
		fileItem: Record<string, unknown>,
		patch: Record<string, unknown> = {}
	) => {
		Object.assign(fileItem, patch);
		files = files;
	};

	const PROGRESS_UI_UPDATE_INTERVAL_MS = 500;

	export const setText = async (text?: string, cb?: (text: string) => void) => {
		const chatInput = document.getElementById('chat-input');

		if (chatInput) {
			chatInputElement?.setText(text);
			chatInputElement?.focus();

			await tick();
			if (cb) await cb(text);
		}
	};

	let loaded = false;
	const suggestions = [];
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

	let fileUploadCapableModels = [];
	const isDrawingModel = (model: Model | undefined) => {
		const capabilities = (model?.info?.meta?.capabilities ?? {}) as Record<string, unknown>;
		const modelType = String((model as (Model & { type?: string }) | undefined)?.type ?? '');
		return Boolean(
			capabilities.is_image_model === true || ['image', 'image_generation'].includes(modelType)
		);
	};
	$: isImageModel =
		activeSelectedModels.length > 0 &&
		activeSelectedModels.every((model) =>
			isDrawingModel($models.find((candidate) => candidate.id === model))
		);
	$: fileUploadCapableModels = isImageModel
		? activeSelectedModels.filter(
				(model) =>
					$models.find((m) => m.id === model)?.info?.meta?.capabilities?.file_upload ?? true
			)
		: activeSelectedModels;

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
				video: { cursor: 'never' } as MediaTrackConstraints & { cursor: 'never' },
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

	const uploadFileHandler = async (file, itemData = {}) => {
		const isImageFile = file?.type?.startsWith('image/');
		const useImageModelUpload = isImageModel && isImageFile;

		const tempItemId = uuidv4();
		const fileItem: any = {
			type: 'file',
			file: '',
			id: null,
			url: '',
			name: file.name,
			content_type: file.type || 'application/octet-stream',
			status: 'uploading',
			size: file.size,
			error: '',
			itemId: tempItemId,
			progress: {
				phase: 'uploading',
				uploadLoaded: 0,
				uploadTotal: file.size,
				uploadPercent: 0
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
			const onUploadProgress = ({ loaded, total, percent }) => {
				const now = Date.now();
				const forceUpdate = percent >= 100 || (total > 0 && loaded >= total);
				if (!forceUpdate && now - lastUploadProgressUpdateAt < PROGRESS_UI_UPDATE_INTERVAL_MS) {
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
			};

			const uploadedFile: any = useImageModelUpload
				? await uploadFile(localStorage.token, file, null, false, { onUploadProgress })
				: null;

			if (uploadedFile) {
				if ('error' in uploadedFile && uploadedFile.error) {
					console.warn('File upload warning:', uploadedFile.error);
					toast.warning(uploadedFile.error);
				}

				fileItem.status = 'uploaded';
				fileItem.progress = {
					...(fileItem.progress ?? {}),
					phase: 'completed',
					uploadLoaded: file.size,
					uploadTotal: file.size,
					uploadPercent: 100
				};
				fileItem.content_type =
					uploadedFile.meta?.content_type || uploadedFile.content_type || fileItem.content_type;
				fileItem.file = uploadedFile;
				fileItem.id = uploadedFile.id;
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
		if (isImageModel) {
			const imageFiles = inputFiles.filter((file) => file?.type?.startsWith('image/'));
			if (imageFiles.length !== inputFiles.length) {
				toast.error($i18n.t('Drawing models only accept image files.'));
			}
			inputFiles = imageFiles;
			if (inputFiles.length === 0) return;
		}

		if (
			isImageModel &&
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
				isImageModel &&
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

			if (file['type'].startsWith('image/') && isImageModel) {
				const compressImageHandler = async (
					imageUrl: string,
					settings: Pick<import('$lib/stores').Settings, 'imageCompression' | 'imageCompressionSize'>,
					config: Pick<NonNullable<typeof $config>, 'file'>
				) => {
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
					let imageUrl = reader.result as string;

					// Compress the image if settings or config require it
					imageUrl = await compressImageHandler(imageUrl, $settings, $config);

					const blob = await (await fetch(imageUrl)).blob();
					const compressedFile = new File([blob], file.name, { type: file.type });

					void uploadFileHandler(compressedFile);
				};

				reader.readAsDataURL(file['type'] === 'image/heic' ? await convertHeicToJpeg(file) : file);
			} else {
				void uploadFileHandler(file);
			}
		});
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
						accept={isImageModel ? 'image/*' : undefined}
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

					<form
						class="w-full flex flex-col gap-1.5"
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
								class="chat-composer-surface relative flex w-full flex-1 flex-col px-1"
							dir={$settings?.chatDirection === 'RTL' ? 'rtl' : $settings?.chatDirection === 'LTR' ? 'ltr' : 'auto'}
						>
							{#if !inputExpanded}
								<!-- Collapsed: expand icon at top-right corner of input box -->
								<div class="absolute top-1.5 right-8 z-20">
									<div class="relative group">
										<button
											type="button"
											class="flex items-center justify-center w-4 h-4 rounded text-gray-300 dark:text-gray-600 hover:text-gray-500 dark:hover:text-gray-400 transition-all duration-200"
											aria-label={$i18n.t('Expand')}
											on:click={() => setInputExpanded(true)}
										>
											<svg
												class="w-[9px] h-[9px] group-hover:hidden"
												viewBox="0 0 24 24"
												fill="none"
												stroke="currentColor"
												stroke-width="4"
												stroke-linecap="round"
											>
												<path d="M 2 2 A 20 20 0 0 1 22 22" />
											</svg>
											<svg
												class="w-3 h-3 hidden group-hover:block"
												viewBox="0 0 24 24"
												fill="none"
												stroke="currentColor"
												stroke-width="2.5"
												stroke-linecap="round"
												stroke-linejoin="round"
											>
												<path d="M 13 3 H 21 V 11" />
												<path d="M 11 21 H 3 V 13" />
											</svg>
										</button>
										<div
											class="absolute right-0 top-full mt-2 px-1.5 py-0.5 text-xs rounded bg-gray-800 text-white dark:bg-gray-200 dark:text-gray-800 whitespace-nowrap opacity-0 group-hover:opacity-100 transition-opacity duration-200 pointer-events-none z-30"
										>
											{$i18n.t('Expand')}
										</div>
									</div>
								</div>
							{:else}
								<!-- Expanded: isolated top bar with hint + collapse icon -->
								<div class="flex justify-end items-center pr-3.5 pt-1 pb-0.5 gap-1.5 shrink-0">
									<span
										class="text-[11px] leading-none text-gray-400 dark:text-gray-500 select-none"
									>
										{$i18n.t('{{key}} for new line', {
											key: $settings?.ctrlEnterToSend ? 'Enter' : 'Shift+Enter'
										})}
									</span>
									<div class="relative group">
										<button
											type="button"
											class="flex items-center justify-center w-4 h-4 rounded text-gray-300 dark:text-gray-600 hover:text-gray-500 dark:hover:text-gray-400 transition-all duration-200"
											aria-label={$i18n.t('Collapse')}
											on:click={() => setInputExpanded(false)}
										>
											<svg
												class="w-3 h-3"
												viewBox="0 0 24 24"
												fill="none"
												stroke="currentColor"
												stroke-width="2.5"
												stroke-linecap="round"
												stroke-linejoin="round"
											>
												<path d="M 21 10 H 14 V 3" />
												<path d="M 3 14 H 10 V 21" />
											</svg>
										</button>
										<div
											class="absolute right-0 top-full mt-2 px-1.5 py-0.5 text-xs rounded bg-gray-800 text-white dark:bg-gray-200 dark:text-gray-800 whitespace-nowrap opacity-0 group-hover:opacity-100 transition-opacity duration-200 pointer-events-none z-30"
										>
											{$i18n.t('Collapse')}
										</div>
									</div>
								</div>
							{/if}

							{#if files.length > 0}
								<div
									class="mx-2 mt-2.5 pb-1.5 flex items-center flex-wrap gap-2 {!inputExpanded
										? 'pr-12'
										: ''}"
									dir={$settings?.chatDirection === 'RTL' ? 'rtl' : $settings?.chatDirection === 'LTR' ? 'ltr' : 'auto'}
								>
									{#each files as file, fileIdx}
										{#if isImageModel && (file.type === 'image' || (file?.content_type ?? '').startsWith('image/'))}
											{@const fileUrl =
												file.url?.startsWith('data') || file.url?.startsWith('http')
													? file.url
													: `${WEBUI_API_BASE_URL}/files/${file.url}${file?.content_type ? '/content' : ''}`}
											<div class=" relative group">
												<div class="relative flex items-center">
													<Image
														src={fileUrl}
														alt=""
														imageClassName=" size-10 rounded-xl object-cover"
													/>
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
											/>
										{/if}
									{/each}
								</div>
							{/if}

							<div class="relative px-2.5 flex flex-col">
								<div
									class="{inputExpanded
										? 'overflow-auto'
										: 'scrollbar-hidden overflow-auto'} rtl:text-right ltr:text-left bg-transparent dark:text-gray-100 outline-hidden w-full pb-1 px-1 resize-none transition-[min-height,max-height,padding] duration-300 ease-in-out {inputExpanded
										? 'min-h-[400px] max-h-[400px]'
										: 'min-h-0 h-fit max-h-36'} {!inputExpanded
										? 'pt-0 pr-12 collapsed-input'
										: ''}"
									id="chat-input-container"
									on:transitionend={handleInputTransitionEnd}
								>
									{#if suggestions}
										{#key $settings?.richTextInput ?? true}
											{#key $settings?.showFormattingToolbar ?? false}
												<RichTextInput
													bind:this={chatInputElement}
													id="chat-input"
													className={`input-prose min-h-0 ${inputExpanded ? 'h-full' : 'h-auto'}`}
													editable={true}
													onChange={(content) => {
														prompt = content.md;
													}}
													json={true}
													richText={$settings?.richTextInput ?? true}
													messageInput={true}
													showFormattingToolbar={$settings?.showFormattingToolbar ?? false}
													floatingMenuPlacement={'top-start'}
													shiftEnter={!($settings?.ctrlEnterToSend ?? false) &&
														!$mobile &&
														!(
															'ontouchstart' in window ||
															navigator.maxTouchPoints > 0 ||
															(navigator as Navigator & { msMaxTouchPoints?: number }).msMaxTouchPoints > 0
														)}
													placeholder={placeholder ? placeholder : $i18n.t('Send a Message')}
													largeTextAsFile={($settings?.largeTextAsFile ?? true) && !shiftKey}
													pastedTextCharacterLimit={normalizePastedTextLimit(
														$settings.pastedTextCharacterLimit
													)}
													{suggestions}
													oncompositionstart={() => (isComposing = true)}
													oncompositionend={(e) => {
														compositionEndedAt = e.timeStamp;
														isComposing = false;
													}}
													on:keydown={async (event: CustomEvent<{ event: KeyboardEvent }>) => {
														const e = event.detail.event;

														const isCtrlPressed = e.ctrlKey || e.metaKey; // metaKey is for Cmd key on Mac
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

																(editButton as HTMLButtonElement | undefined)?.click();
															}
														}

														if (
															!$mobile ||
															!(
																'ontouchstart' in window ||
																navigator.maxTouchPoints > 0 ||
																(navigator as Navigator & { msMaxTouchPoints?: number }).msMaxTouchPoints > 0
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
													}}
													on:paste={async (event: CustomEvent<{ event: ClipboardEvent }>) => {
														const e = event.detail.event;

														const clipboardData = e.clipboardData || (window as Window & { clipboardData?: DataTransfer }).clipboardData;

														if (clipboardData && clipboardData.items) {
															for (const item of clipboardData.items) {
																if (item.type === 'text/plain') {
																	if (($settings?.largeTextAsFile ?? true) && !shiftKey) {
																		const text = clipboardData.getData('text/plain');

																		if (
																			text.length >
																			normalizePastedTextLimit($settings.pastedTextCharacterLimit)
																		) {
																			e.preventDefault();
																			const blob = new Blob([text], { type: 'text/plain' });
																			const file = new File(
																				[blob],
																				`Pasted_Text_${Date.now()}.txt`,
																				{
																					type: 'text/plain'
																				}
																			);

																			await uploadFileHandler(file);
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
										{screenCaptureHandler}
										{inputFilesHandler}
										uploadFilesHandler={() => {
											filesInputElement.click();
										}}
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
										<div class=" flex items-center">
											<Tooltip
												content={uploadPending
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
