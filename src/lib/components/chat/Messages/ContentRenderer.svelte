<script>
	import { tick } from 'svelte';

	import Markdown from './Markdown.svelte';
	import {
		artifactCode,
		chatId,
		mobile,
		settings,
		showArtifacts,
		showControls,
		showEmbeds
	} from '$lib/stores';

	export let id;
	export let content;

	export let done = true;
	export let model = null;
	export let sources = null;

	export let save = false;
	export let preview = false;

	export let editCodeBlock = true;
	export let topPadding = false;

	export let onSave = (e) => {};
	export let onSourceClick = (e) => {};
	export let onTaskClick = (e) => {};

	let sourceIds = [];
	$: getSourceIds(sources);

	const getSourceIds = (sources) => {
		const result = [];
		for (const source of sources ?? []) {
			for (let index = 0; index < (source.document ?? []).length; index++) {
				if (model?.info?.meta?.capabilities?.citations == false) {
					result.push('N/A');
					continue;
				}
				const metadata = source.metadata?.[index];
				const id = metadata?.source ?? 'N/A';
				if (metadata?.name) {
					result.push(metadata.name);
				} else if (id.startsWith('http://') || id.startsWith('https://')) {
					result.push(id);
				} else {
					result.push(source?.source?.name ?? id);
				}
			}
		}
		sourceIds = [...new Set(result)];
	};

	let autoOpenedArtifactIds = new Set();

	const hasClosingCodeFence = (raw = '') => /(?:^|\n)```[ \t]*$/.test(raw.trimEnd());

	const markdownUpdateHandler = async (token, codeBlockId = '') => {
		const { lang = '', raw = '', text: code = '' } = token;
		const normalizedLang = lang.toLowerCase();
		const isArtifact =
			['html', 'svg'].includes(normalizedLang) ||
			(normalizedLang === 'xml' && code.toLowerCase().includes('<svg'));
		const artifactId = codeBlockId || `${normalizedLang}:${raw}`;

		if (
			($settings?.detectArtifacts ?? true) &&
			isArtifact &&
			hasClosingCodeFence(raw) &&
			!autoOpenedArtifactIds.has(artifactId) &&
			!$mobile &&
			$chatId
		) {
			autoOpenedArtifactIds.add(artifactId);
			await tick();
			showArtifacts.set(true);
			showControls.set(true);
		}
	};

</script>

<div>
	<Markdown
		{id}
		{content}
		{model}
		{save}
		{preview}
		{done}
		{editCodeBlock}
		{topPadding}
		{sourceIds}
		{onSourceClick}
		{onTaskClick}
		{onSave}
			onUpdate={markdownUpdateHandler}
		onPreview={async (value) => {
			console.log('Preview', value);
			await artifactCode.set(value);
			await showControls.set(true);
			await showArtifacts.set(true);
			await showEmbeds.set(false);
		}}
	/>
</div>
