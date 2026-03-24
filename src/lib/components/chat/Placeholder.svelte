<script lang="ts">
	import { marked } from 'marked';
	import { getContext, createEventDispatcher } from 'svelte';
	import { fade } from 'svelte/transition';

	import { getChatList } from '$lib/apis/chats';
	import {
		config,
		user,
		models as availableModels,
		selectedFolder,
		chats,
		currentChatPage,
		type Model
	} from '$lib/stores';
	import { sanitizeResponseContent } from '$lib/utils';
	import { WEBUI_API_BASE_URL } from '$lib/constants';

	import Suggestions from './Suggestions.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import MessageInput from './MessageInput.svelte';
	import FolderPlaceholder from './Placeholder/FolderPlaceholder.svelte';
	import FolderTitle from './Placeholder/FolderTitle.svelte';

	const dispatch = createEventDispatcher();
	const i18n = getContext('i18n');

	type ThinkingMode =
		| 'flash'
		| 'chat'
		| 'none'
		| 'instant'
		| 'think'
		| 'search'
		| 'low'
		| 'medium'
		| 'high'
		| 'xhigh'
		| 'max';

	export let createMessagePair: ((prompt: string) => void) | undefined;
	export let stopResponse: (() => void) | undefined;
	export let autoScroll = false;
	export let atSelectedModel: Model | undefined;
	export let selectedModels: string[] = [''];
	export let history: unknown;
	export let prompt = '';
	export let files: unknown[] = [];
	export let messageInput = null;
	export let selectedToolIds: string[] = [];
	export let selectedFilterIds: string[] = [];
	export let showCommands = false;
	export let codeInterpreterEnabled = false;
	export let webSearchEnabled = false;
	export let reasoningEffort: ThinkingMode = 'instant';
	export let onUpload: (event: unknown) => void = () => {};
	export let onSelect: (event: unknown) => void = () => {};
	export let onChange: (event: unknown) => void = () => {};
	export let toolServers: unknown[] = [];
	export let dragged = false;

	let models: Model[] = [];
	let selectedModelIdx = 0;

	$: models = selectedModels
		.map((id) => $availableModels.find((model) => model.id === id))
		.filter((model): model is Model => Boolean(model));
	$: selectedModelIdx = models.length > 0 ? Math.min(selectedModelIdx, models.length - 1) : 0;
	$: selectedModel = models[selectedModelIdx];
	$: selectedModelDescription = selectedModel?.info?.meta?.description ?? '';
	$: selectedModelDescriptionHtml = marked.parse(
		sanitizeResponseContent(selectedModelDescription).replaceAll('\n', '<br>')
	);

	const refreshChats = async () => {
		await chats.set(await getChatList(localStorage.token, $currentChatPage));
		currentChatPage.set(1);
	};
</script>

<div class="m-auto w-full max-w-6xl px-2 @2xl:px-20 translate-y-6 py-24 text-center">
	<div
		class="w-full text-3xl text-gray-800 dark:text-gray-100 text-center flex items-center gap-4 font-primary"
	>
		<div class="w-full flex flex-col justify-center items-center">
			{#if $selectedFolder}
				<FolderTitle
					folder={$selectedFolder}
					onUpdate={refreshChats}
					onDelete={async () => {
						await refreshChats();
						selectedFolder.set(null);
					}}
				/>
			{:else}
				<div class="flex flex-row justify-center gap-3 @sm:gap-3.5 w-fit px-5 max-w-xl">
					<div class="flex shrink-0 justify-center">
						<div class="flex -space-x-4 mb-0.5" in:fade={{ duration: 100 }}>
							{#each models as model, modelIdx}
								<Tooltip
									content={(models[modelIdx]?.info?.meta?.tags ?? [])
										.map((tag) => tag.name.toUpperCase())
										.join(', ')}
									placement="top"
								>
									<button
										aria-hidden={models.length <= 1}
										aria-label={$i18n.t('Get information on {{name}} in the UI', {
											name: models[modelIdx]?.name
										})}
										on:click={() => {
											selectedModelIdx = modelIdx;
										}}
									>
										<img
											src={`${WEBUI_API_BASE_URL}/models/model/profile/image?id=${model?.id}&lang=${$i18n.language}`}
											class="size-9 @sm:size-10 rounded-full border-[1px] border-gray-100 dark:border-none"
											alt=""
											aria-hidden="true"
											draggable="false"
										/>
									</button>
								</Tooltip>
							{/each}
						</div>
					</div>

					<div
						class="text-3xl @sm:text-3xl line-clamp-1 flex items-center"
						in:fade={{ duration: 100 }}
					>
						{#if selectedModel?.name}
							<Tooltip content={selectedModel.name} placement="top" className="flex items-center">
								<span class="line-clamp-1">{selectedModel.name}</span>
							</Tooltip>
						{:else}
							{$i18n.t('Hello, {{name}}', { name: $user?.name })}
						{/if}
					</div>
				</div>

				<div class="flex mt-1 mb-2">
					<div in:fade={{ duration: 100, delay: 50 }}>
						{#if selectedModelDescription}
							<Tooltip className="w-fit" content={selectedModelDescriptionHtml} placement="top">
								<div
									class="mt-0.5 px-2 text-sm font-normal text-gray-500 dark:text-gray-400 line-clamp-2 max-w-xl markdown"
								>
									<!-- eslint-disable-next-line svelte/no-at-html-tags -->
									{@html selectedModelDescriptionHtml}
								</div>
							</Tooltip>

							{#if selectedModel?.info?.meta?.user}
								<div class="mt-0.5 text-sm font-normal text-gray-400 dark:text-gray-500">
									By
									{#if selectedModel.info.meta.user.community}
										<a href="https://openwebui.com/m/{selectedModel.info.meta.user.username}">
											{selectedModel.info.meta.user.name
												? selectedModel.info.meta.user.name
												: `@${selectedModel.info.meta.user.username}`}
										</a>
									{:else}
										{selectedModel.info.meta.user.name}
									{/if}
								</div>
							{/if}
						{/if}
					</div>
				</div>
			{/if}

			<div class="text-base font-normal @md:max-w-3xl w-full py-3 {atSelectedModel ? 'mt-2' : ''}">
				<MessageInput
					bind:this={messageInput}
					{history}
					{selectedModels}
					bind:files
					bind:prompt
					bind:autoScroll
					bind:reasoningEffort
					bind:selectedToolIds
					bind:selectedFilterIds
					bind:codeInterpreterEnabled
					bind:webSearchEnabled
					bind:atSelectedModel
					bind:showCommands
					bind:dragged
					{toolServers}
					{stopResponse}
					{createMessagePair}
					placeholder={$i18n.t('How can I help you today?')}
					{onChange}
					{onUpload}
					on:submit={(event) => {
						dispatch('submit', event.detail);
					}}
				/>
			</div>
		</div>
	</div>

	{#if $selectedFolder}
		<div
			class="mx-auto px-4 md:max-w-3xl md:px-6 font-primary min-h-62"
			in:fade={{ duration: 200, delay: 200 }}
		>
			<FolderPlaceholder folder={$selectedFolder} />
		</div>
	{:else}
		<div class="mx-auto max-w-2xl font-primary mt-2" in:fade={{ duration: 200, delay: 200 }}>
			<div class="mx-5">
				<Suggestions
					suggestionPrompts={atSelectedModel?.info?.meta?.suggestion_prompts ??
						selectedModel?.info?.meta?.suggestion_prompts ??
						$config?.default_prompt_suggestions ??
						[]}
					inputValue={prompt}
					{onSelect}
				/>
			</div>
		</div>
	{/if}
</div>
