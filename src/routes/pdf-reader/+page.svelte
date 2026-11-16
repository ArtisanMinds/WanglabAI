<script lang="ts">
	import { onMount } from 'svelte';
	import PDFViewer from '$lib/components/common/PDFViewer.svelte';
	import { pdfReaderMessage, type PdfReadingProgress, type PdfTextSelection } from '$lib/utils/pdfReader';
	let data: Uint8Array | null = null;
	let documentId = '';
	let initialPage = 1;
	let channel = '';
	const textSelected = (selection: PdfTextSelection) => {
		window.parent.postMessage({ type: 'wangh:pdf:selection', channel, ...selection }, window.origin);
	};
	const pageChanged = (progress: PdfReadingProgress) => {
		window.parent.postMessage({ type: 'wangh:pdf:page', channel, ...progress }, window.origin);
	};
	onMount(() => {
		if (window.parent === window) return;
		channel = new URL(window.location.href).searchParams.get('channel') ?? '';
		const receive = (event: MessageEvent) => {
			const message = pdfReaderMessage(event, window.parent, window.origin, channel);
			if (!message) return;
			documentId = message.documentId;
			initialPage = message.page;
			data = message.data;
		};
		window.addEventListener('message', receive);
		window.parent.postMessage({ type: 'wangh:pdf:ready', channel }, window.origin);
		return () => window.removeEventListener('message', receive);
	});
</script>

<svelte:head><title>PDF</title></svelte:head>
<div class="h-dvh w-full overflow-hidden">
	<PDFViewer {data} {documentId} {initialPage} onPageChange={pageChanged} onTextSelection={textSelected} className="h-full w-full" />
</div>
