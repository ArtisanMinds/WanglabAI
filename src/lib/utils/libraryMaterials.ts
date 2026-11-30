import type { LibraryMaterial } from '$lib/apis/library';
import { translationUsesSource } from './libraryTranslation';
import type { LibraryPassage } from '$lib/utils/libraryConversation';
import { pdfSourceTextRect, pdfTextColumns, type PdfMaterialRegion } from '$lib/utils/pdfReader';
type Translate = (key: string, options?: Record<string, unknown>) => string;
const singular = { figure: 'Figure', table: 'Table', formula: 'Equation', algorithm: 'Algorithm' };
export function materialLabel(item: LibraryMaterial, t: Translate) {
	const label = item.label?.trim();
	if (item.kind === 'formula') {
		const number = label?.match(/^(?:(?:equation|eq|formula)\.?\s*|公式\s*)?[(（]?([A-Za-z]*\d[\w.-]*)[)）]?\s*$/iu)?.[1];
		return number ? t('Equation ({{number}})', { number }) : t(singular.formula);
	}
	return label ? label.replace(/^(?:figure|fig|table|algorithm|pseudo[ -]?code)\b\.?/i, t(singular[item.kind]))
		: t(singular[item.kind]);
}
export const materialRegionId = (item: LibraryMaterial) => item.region_id || item.id || `material-${item.index}`;

const tableNumber = /^(?:table\s*|表\s*)([A-Za-z]?\d+(?:[.-]\d+)*[a-z]?|[IVXLCDM]+)(?=\s|[.\u3002:：、–—-]|$)/iu;

/** Hide repeated table labels and isolated page furniture in the translated display. */
export function translatedTableDisplay(item: LibraryMaterial, targetLanguage = '', sourceLanguage = ''): { label: LibraryMaterial; text: string; caption: string } {
	const originalCaption = translationUsesSource({language:item.caption_language}, targetLanguage, sourceLanguage, {source:item.caption, translation:item.caption_translation})
		? item.caption?.trim() || '' : item.caption_translation?.trim() || item.caption?.trim() || '';
	const text = translationUsesSource(item, targetLanguage, sourceLanguage, {source:item.text, translation:item.translation}) ? item.text : item.translation;
	if (item.kind !== 'table') return { label: item, text: text ?? '', caption: originalCaption };
	const labelNumber = item.label?.match(tableNumber)?.[1] ?? /^([A-Za-z]?\d+(?:[.-]\d+)*[a-z]?|[IVXLCDM]+)$/iu.exec(item.label?.trim() ?? '')?.[1];
	const stripLabel = (value: string, match: RegExpMatchArray) => value.slice(match[0].length).replace(/^[\s.\u3002:：、–—-]+/u, '');
	const heading = item.label?.match(tableNumber);
	const page = item.page_index + 1;
	const clean = (text: string, caption = false) => text.trim().split(/\r?\n/u).map(line => {
		const value = line.trim();
		const pageMarker = /^(?:第\s*(\d+)\s*页|p(?:age)?\.?\s*(\d+))$/iu.exec(value);
		if (pageMarker || (!caption && value === String(page))) return '';
		const match = value.match(tableNumber);
		if (!match || (labelNumber && match[1].toLowerCase() !== labelNumber.toLowerCase())) return line;
		const rest = stripLabel(value, match);
		return caption || !rest ? rest : line;
	}).join('\n').trim();
	return { label: labelNumber ? { ...item, label: `Table ${labelNumber}` } : item,
		text: clean(text?.trim() || item.text || ''),
		caption: clean(originalCaption, true) || (heading ? stripLabel(item.label, heading) : '') };
}

/** Model hints and whole-page fallbacks must never become selectable source evidence. */
export function confirmedMaterialRegion(item: LibraryMaterial, t: Translate, columns?: ReturnType<typeof pdfTextColumns>): PdfMaterialRegion | null {
	if (item.crop_available !== true || item.geometry_status !== 'verified'
		|| !['text_layer', 'ocr', 'structure'].includes(item.bbox_source ?? '')
		|| !Number.isSafeInteger(item.page_index) || item.page_index < 0
		|| !Array.isArray(item.bbox) || item.bbox.length !== 4
		|| item.bbox.some(value => !Number.isFinite(value) || value < 0 || value > 1)
		|| item.bbox[2] <= item.bbox[0] || item.bbox[3] <= item.bbox[1]) return null;
	const page = item.page_index + 1;
	const region: PdfMaterialRegion = { id: materialRegionId(item), page, label: materialLabel(item, t), rect: pdfSourceTextRect(page, item.bbox) };
	if (item.kind !== 'formula' || !columns) return region;
	const [left, top, right, bottom] = item.bbox;
	const column = right <= columns.cut ? columns.left : left >= columns.cut ? columns.right : null;
	if (!column || right < column.left || left > column.right) return region;
	return { ...region, hitRect: pdfSourceTextRect(page, [Math.min(left, column.left), top, Math.max(right, column.right), bottom]) };
}

export function materialPassage(item: LibraryMaterial, t: Translate, source: Pick<LibraryPassage, 'paperId' | 'documentId' | 'filename'>): LibraryPassage {
	const page = item.page_index + 1;
	const rawLabel = item.label?.trim() || '';
	const heading = rawLabel.match(/^(?:(?:figure|fig|table|equation|eq|formula|algorithm|pseudo[ -]?code|图|表|公式|算法)\.?\s*)?[(（]?([A-Za-z]*\d+(?:[.-]\d+)*[a-z]?|[IVXLCDM]+)(?=[)）\s.:：、—–-]|$)/iu);
	const number = heading?.[1];
	const kind = t(singular[item.kind]);
	const name = !number ? kind : item.kind === 'formula' ? t('Equation ({{number}})', { number }) : `${kind} ${number}`;
	const label = `${name} · ${t('Reading page {{number}}', { number: page })}`;
	const caption = item.caption?.trim() || rawLabel.slice(heading?.[0].length ?? 0).replace(/^[)）\s.:：、—–-]+/u, '');
	const body = item.kind === 'figure' ? '' : item.text.trim();
	return { ...source, page, endPage: page, label, regionId: materialRegionId(item), translated: false,
		text: [caption, body !== caption ? body : ''].filter(Boolean).join('\n\n') };
}
export async function imageDataUrl(url: string) {
	const blob = await (await fetch(url)).blob();
	return new Promise<string>((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(String(reader.result)); reader.onerror = reject; reader.readAsDataURL(blob); });
}
