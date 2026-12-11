<script context="module">
	import { marked, Marked } from 'marked';

	import markedExtension from '$lib/utils/marked/extension';
	import markedKatexExtension from '$lib/utils/marked/katex-extension';
	import { disableSingleTilde } from '$lib/utils/marked/strikethrough-extension';
	import { mentionExtension } from '$lib/utils/marked/mention-extension';
	import colonFenceExtension from '$lib/utils/marked/colon-fence-extension';
	import footnoteExtension from '$lib/utils/marked/footnote-extension';
	import citationExtension from '$lib/utils/marked/citation-extension';
	import scientificScriptExtension from '$lib/utils/marked/scientific-script-extension';

	const options = {
		throwOnError: false,
		breaks: true
	};

	const markdownExtensions = [
		markedKatexExtension(options), markedExtension(options), citationExtension(options),
		footnoteExtension(options), colonFenceExtension(), disableSingleTilde,
		{ extensions: [mentionExtension({ triggerChar: '@' }), mentionExtension({ triggerChar: '#' }), mentionExtension({ triggerChar: '$' })] }
	];
	marked.use(...markdownExtensions);
	// Library paper text accepts only complete, attribute-free numeric sup/sub tokens.
	// The ordinary chat lexer keeps its existing HTML policy.
	const scientificMarked = new Marked(...markdownExtensions, scientificScriptExtension());
</script>

<script>
	import { onDestroy } from 'svelte';
	import { replaceTokens, processResponseContent } from '$lib/utils';
	import { user } from '$lib/stores';

	import MarkdownTokens from './Markdown/MarkdownTokens.svelte';

	export let id = '';
	export let content;
	export let done = true;
	export let model = null;
	export let save = false;
	export let preview = false;
	export let scientificText = false;

	export let paragraphTag = 'p';
	export let editCodeBlock = true;
	export let topPadding = false;

	export let sourceIds = [];

	export let onSave = () => {};
	export let onUpdate = () => {};

	export let onPreview = () => {};

	/** @type {(sourceId: string | number) => void} */
	export let onSourceClick = () => {};
	export let onTaskClick = () => {};

	let tokens = [];
	let pendingUpdate = null;
	let lastContent = '';
	let lastParsedContent = '';
	let lastScientificText = false;

	const parseTokens = () => {
		const scientificChanged = scientificText !== lastScientificText;
		if (content === lastContent && !scientificChanged) return;
		lastContent = content;
		lastScientificText = scientificText;

		const processed = replaceTokens(processResponseContent(content), model?.name, $user?.name);
		if (processed === lastParsedContent && !scientificChanged) return;
		lastParsedContent = processed;

		tokens = (scientificText ? scientificMarked : marked).lexer(processed);
	};

	const updateHandler = (content, _scientificText) => {
		if (content && !pendingUpdate) {
			pendingUpdate = requestAnimationFrame(() => {
				pendingUpdate = null;
				parseTokens();
			});
		}
	};

	$: updateHandler(content, scientificText);

	onDestroy(() => {
		cancelAnimationFrame(pendingUpdate);
	});
</script>

{#key id}
	<MarkdownTokens
		{tokens}
		{id}
		{done}
		{save}
		{preview}
		{paragraphTag}
		{editCodeBlock}
		{sourceIds}
		{topPadding}
		{onTaskClick}
		{onSourceClick}
		{onSave}
		{onUpdate}
		{onPreview}
	/>
{/key}
