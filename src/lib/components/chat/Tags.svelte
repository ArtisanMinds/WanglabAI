<script>
	import {
		addTagById,
		deleteTagById,
		getAllTags,
		getChatList,
		getChatListByTagName,
		getTagsById,
		updateChatById
	} from '$lib/apis/chats';
	import {
		tags as _tags,
		chats,
		pinnedChats,
		currentChatPage,
		scrollPaginationEnabled
	} from '$lib/stores';
	import { createEventDispatcher, onMount } from 'svelte';

	const dispatch = createEventDispatcher();

	import Tags from '../common/Tags.svelte';
	import { toast } from 'svelte-sonner';

	export let chatId = '';
	export let disabled = false;
	let tags = [];

	const getTags = async (targetChatId = chatId) => {
		if (!targetChatId) return [];

		return await getTagsById(localStorage.token, targetChatId).catch(async (error) => {
			return [];
		});
	};

	const addTag = async (tagName) => {
		const targetChatId = chatId;
		if (!targetChatId) return;

		const res = await addTagById(localStorage.token, targetChatId, tagName).catch(async (error) => {
			toast.error(`${error}`);
			return null;
		});
		if (!res) {
			return;
		}

		const updatedTags = await getTags(targetChatId);
		if (chatId === targetChatId) tags = updatedTags;

		await updateChatById(localStorage.token, targetChatId, {
			tags: updatedTags
		});
		if (chatId !== targetChatId) return;

		await _tags.set(await getAllTags(localStorage.token));
		dispatch('add', {
			name: tagName
		});
	};

	const deleteTag = async (tagName) => {
		const targetChatId = chatId;
		if (!targetChatId) return;

		const res = await deleteTagById(localStorage.token, targetChatId, tagName);
		const updatedTags = await getTags(targetChatId);
		if (chatId === targetChatId) tags = updatedTags;

		await updateChatById(localStorage.token, targetChatId, {
			tags: updatedTags
		});
		if (chatId !== targetChatId) return;

		await _tags.set(await getAllTags(localStorage.token));
		dispatch('delete', {
			name: tagName
		});
	};

	onMount(async () => {
		const targetChatId = chatId;
		if (!targetChatId) return;

		const loadedTags = await getTags(targetChatId);
		if (chatId === targetChatId) tags = loadedTags;
	});
</script>

<Tags
	{tags}
	{disabled}
	suggestionTags={$_tags ?? []}
	on:delete={(e) => {
		deleteTag(e.detail);
	}}
	on:add={(e) => {
		addTag(e.detail);
	}}
/>
