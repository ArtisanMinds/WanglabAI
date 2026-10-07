import mammoth from 'mammoth';
import DOMPurify from 'dompurify';
import type { DshDocxPreviewContent } from './dshSurface';

/** Keep embedded images out of the HTML parser and transfer their bytes separately. */
export async function convertDocxPreview(buffer: ArrayBuffer): Promise<DshDocxPreviewContent> {
	const images: DshDocxPreviewContent['images'] = [];
	let imageBytes = 0;
	const result = await mammoth.convertToHtml({ arrayBuffer: buffer }, {
		convertImage: mammoth.images.imgElement(async (image) => {
			const raw = await image.readAsArrayBuffer();
			// Mammoth's browser reader returns a typed array despite its ArrayBuffer declaration.
			const data = ArrayBuffer.isView(raw)
				? new Uint8Array(raw.buffer, raw.byteOffset, raw.byteLength).slice().buffer
				: raw;
			imageBytes += data.byteLength;
			if (imageBytes > 50 * 1024 * 1024 || images.length >= 512) {
				throw new Error('DOCX preview images exceed 50 MB');
			}
			const index = images.length;
			images.push({ mediaType: image.contentType, buffer: data });
			return { src: `#wangh-docx-image-${index}` };
		})
	});
	return { html: DOMPurify.sanitize(result.value), images };
}
