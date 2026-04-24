<script lang="ts">
	import { getContext, onMount, tick } from 'svelte';

	const i18n = getContext('i18n');

	export let id = '';
	export let value = '';
	export let boilerplate = '';
	export let lang = '';
	export let wrapCode = false;
	export let onSave: (() => void | Promise<void>) | undefined = undefined;
	export let onChange: ((value: string) => void) | undefined = undefined;
	export let preload = true;
	export let loadingLabel = '';

	let CodeEditorComponent: typeof import('./CodeEditor.svelte').default | null = null;
	let editorRef: {
		focus?: () => void;
		formatPythonCodeHandler?: () => Promise<boolean>;
	} | null = null;

	let loadPromise: Promise<typeof import('./CodeEditor.svelte').default> | null = null;

	const loadEditor = async () => {
		if (CodeEditorComponent) {
			return CodeEditorComponent;
		}

		if (!loadPromise) {
			loadPromise = import('./CodeEditor.svelte').then((mod) => {
				CodeEditorComponent = mod.default;
				return mod.default;
			});
		}

		return await loadPromise;
	};

	export const focus = async () => {
		await loadEditor();
		await tick();
		editorRef?.focus?.();
	};

	export const formatPythonCodeHandler = async () => {
		await loadEditor();
		await tick();
		return (await editorRef?.formatPythonCodeHandler?.()) ?? false;
	};

	onMount(() => {
		if (preload) {
			void loadEditor();
		}
	});
</script>

{#if CodeEditorComponent}
	<svelte:component
		this={CodeEditorComponent}
		bind:this={editorRef}
		{id}
		{value}
		{boilerplate}
		{lang}
		{wrapCode}
		{onSave}
		{onChange}
	/>
{:else}
	<div
		class="flex h-full min-h-[12rem] w-full items-center justify-center rounded-xl border border-dashed border-gray-200/80 bg-gray-50/70 px-4 text-sm text-gray-500 dark:border-gray-800 dark:bg-gray-900/40 dark:text-gray-400"
	>
		{loadingLabel || $i18n.t('Loading editor...')}
	</div>
{/if}
