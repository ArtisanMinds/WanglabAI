/** PDF.js resources are served locally from the same installed version as its worker. */
const resources = import.meta.glob('/node_modules/pdfjs-dist/{cmaps,standard_fonts,wasm}/*', {
	query: '?url', import: 'default', eager: true
}) as Record<string, string>;

async function resource(kind: string, filename: string): Promise<Uint8Array> {
	const url = resources[`/node_modules/pdfjs-dist/${kind}/${filename}`];
	if (!url) throw new Error('PDF resource is unavailable');
	const response = await fetch(url);
	if (!response.ok) throw new Error('PDF resource could not be loaded');
	return new Uint8Array(await response.arrayBuffer());
}

export class PdfCMapReader {
	async fetch({ name }: { name: string }) {
		return { cMapData: await resource('cmaps', `${name}.bcmap`), isCompressed: true };
	}
}

export class PdfFontReader {
	fetch({ filename }: { filename: string }) { return resource('standard_fonts', filename); }
}

export class PdfWasmReader {
	fetch({ filename }: { filename: string }) { return resource('wasm', filename); }
}
