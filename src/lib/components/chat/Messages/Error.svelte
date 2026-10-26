<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';
	import Info from '$lib/components/icons/Info.svelte';
	import { userChatErrorKey } from '$lib/utils/chatError';

	const i18n = getContext<Writable<i18nType>>('i18n');

	export let content: unknown = '';
	$: message = $i18n.t(userChatErrorKey(content));
</script>

<div class="flex my-2 gap-2.5 border px-4 py-3 border-red-600/10 bg-red-600/10 rounded-lg">
	<div class=" self-start mt-0.5">
		<Info className="size-5 text-red-700 dark:text-red-400" />
	</div>

	<div class=" self-center text-sm">
		{message}
	</div>
</div>
