/** PDF.js resources are served locally from the same installed version as its worker. */
const resources = import.meta.glob('/node_modules/pdfjs-dist/{cmaps,standard_fonts,wasm}/*', {
	query: '?url', import: 'default', eager: true
}) as Record<string, string>;

const resourceDirectories = {
	cMapUrl: 'cmaps',
	standardFontDataUrl: 'standard_fonts',
	wasmUrl: 'wasm'
};

export class PdfBinaryDataFactory {
	async fetch({ kind, filename }: { kind: keyof typeof resourceDirectories; filename: string }) {
		const url = resources[`/node_modules/pdfjs-dist/${resourceDirectories[kind]}/${filename}`];
		if (!url) throw new Error('PDF resource is unavailable');
		const response = await fetch(url);
		if (!response.ok) throw new Error('PDF resource could not be loaded');
		return new Uint8Array(await response.arrayBuffer());
	}
}
