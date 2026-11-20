<script lang="ts">
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { getContext } from 'svelte';
	import { FileText, Paperclip, Play } from 'lucide-svelte';

	export let kind: 'wechat' | 'videos' | 'data';
	export let onFiles: (files: FileList) => void;
	const i18n = getContext<Writable<I18n>>('i18n');
	let dragging = false;
	$: accept = kind === 'wechat' ? '.pdf,application/pdf' : kind === 'videos' ? 'video/*,audio/*,.mov,.m4v,.mkv,.avi,.wmv,.mpg,.mpeg,.ogv,.flv' : undefined;
	$: icon = kind === 'wechat' ? FileText : kind === 'videos' ? Play : Paperclip;
	$: label = kind === 'wechat' ? 'Upload WeChat PDF' : kind === 'videos' ? 'Add videos' : 'Add files';
</script>

<!-- svelte-ignore a11y-no-noninteractive-element-interactions -->
<label class="flex min-h-11 min-w-0 cursor-pointer items-center justify-center gap-2 rounded-xl border border-dashed px-2 py-1.5 text-xs text-gray-500 transition-colors focus-within:ring-2 {dragging ? 'border-blue-400 bg-blue-50/60 dark:bg-blue-500/10' : 'border-gray-200 hover:bg-gray-50 dark:border-gray-800 dark:hover:bg-gray-850'}"
	on:dragover|preventDefault={() => dragging = true} on:dragleave={() => dragging = false}
	on:drop|preventDefault={(event) => { dragging = false; if (event.dataTransfer) onFiles(event.dataTransfer.files); }}>
	<svelte:component this={icon} class="size-3.5 shrink-0" />
	<span class="font-medium text-gray-700 dark:text-gray-200">{$i18n.t(label)}</span>
	<input type="file" multiple {accept} class="sr-only" on:change={(event) => {
		if (event.currentTarget.files) onFiles(event.currentTarget.files);
		event.currentTarget.value = '';
	}} />
</label>
