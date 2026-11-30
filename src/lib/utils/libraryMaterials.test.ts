import { describe, expect, it } from 'vitest';
import type { LibraryMaterial } from '$lib/apis/library';
import { confirmedMaterialRegion, materialPassage, materialLabel, translatedTableDisplay } from './libraryMaterials';
import { pdfMaterialAtPoint, pdfTextColumns } from './pdfReader';

const translate = (key: string, options?: Record<string, unknown>) => key.replace(/^Equation \(/, 'Eq. (').replace('{{number}}', String(options?.number ?? ''));
const material: LibraryMaterial = {
	index: 2, page_index: 4, kind: 'formula', label: 'Equation 6', bbox: [.12, .25, .45, .3],
	text: '\\mathbf{x}_{t+1}=f(\\mathbf{x}_t)', translation: '', caption: 'Original caption', caption_translation: '原始图注',
	region_id: 'page-5/eq-6', crop_available: true, bbox_source: 'text_layer', geometry_status: 'verified', geometry_version: 'source-geometry-v2'
};

describe('confirmed PDF material selection', () => {
	it('keeps source-language material and independently translates its foreign caption', () => {
		const bilingual = {...material,kind:'algorithm' as const,language:'zh',caption_language:'en',text:'原文算法',translation:'过期的重复译稿',caption:'English caption',caption_translation:'中文图注'};
		expect(translatedTableDisplay(bilingual, 'zh-CN', 'zh')).toMatchObject({text:'原文算法',caption:'中文图注'});
		expect(translatedTableDisplay({...bilingual,caption_language:'zh',caption:'原文图注'}, 'zh-CN')).toMatchObject({text:'原文算法',caption:'原文图注'});
	});
	it('keeps saved translations of legacy English materials inside a Chinese paper', () => {
		const legacy = {...material,kind:'algorithm' as const,text:'English algorithm',translation:'中文算法',caption:'English caption',caption_translation:'中文图注'};
		expect(translatedTableDisplay(legacy, 'zh-CN', 'zh')).toMatchObject({text:'中文算法',caption:'中文图注'});
	});
	it('keeps source geometry and stable evidence identity on its original page', () => {
		expect(confirmedMaterialRegion(material, translate)).toEqual({
			id: 'page-5/eq-6', page: 5, label: 'Eq. (6)',
			rect: { page: 5, x: .12, y: .25, width: .45 - .12, height: .3 - .25, coordinateSpace: 'pdf' }
		});
	});
	it('rejects model hints, unconfirmed crops, and invalid source boxes', () => {
		const invalid: Partial<LibraryMaterial>[] = [
			{ geometry_status: undefined }, { geometry_status: 'page_only' }, { bbox_source: 'model' }, { bbox_source: 'page' },
			{ crop_available: false }, { crop_available: undefined }, { bbox: [0, 0, 100, 100] },
			{ bbox: [.5, .4, .2, .6] }, { bbox: [.1, Number.NaN, .2, .3] }, { bbox: [] }, { page_index: -1 }
		];
		for (const change of invalid) expect(confirmedMaterialRegion({ ...material, ...change }, translate)).toBeNull();
	});
	it('keeps original evidence and location separate from the compact label', () => {
		const source = {paperId: 'paper-a', documentId: 'document-a', filename: 'paper.pdf'};
		expect(materialPassage(material, translate, source)).toEqual({ ...source, label: 'Eq. (6) · Reading page 5',
			page: 5, endPage: 5, translated: false, regionId: material.region_id, text: `Original caption\n\n${material.text}` });
		const figure = materialPassage({...material, kind: 'figure', label: 'Fig. 1. ' + 'Long caption '.repeat(100)}, translate, source);
		expect(figure.label).toBe('Figure 1 · Reading page 5');
		expect(figure.text).toBe('Original caption');
		const legacy = materialPassage({ ...material, kind: 'figure', label: 'Fig. 1. Legacy diagram caption', caption: '' }, translate, source);
		expect(legacy.label).toBe(figure.label);
		expect(legacy.text).toBe('Legacy diagram caption');
	});
	it('extends only the formula hit area within the measured column', () => {
		const columns = pdfTextColumns(Array.from({ length: 6 }, (_, index) => [
			{ x: .08, y: .12 + index * .03, width: .38, height: .02 },
			{ x: .56, y: .12 + index * .03, width: .35, height: .02 }
		]).flat());
		const left = confirmedMaterialRegion({ ...material, bbox: [.2, .25, .33, .3] }, translate, columns)!;
		const right = confirmedMaterialRegion({ ...material, bbox: [.63, .25, .78, .3] }, translate, columns)!;
		expect(left.rect.x).toBe(.2);
		expect(pdfMaterialAtPoint([left, right], 5, .09, .27)).toBe(left);
		expect(pdfMaterialAtPoint([left, right], 5, .58, .27)).toBe(right);
		expect(pdfMaterialAtPoint([left, right], 5, .5, .27)).toBeNull();
		expect(pdfMaterialAtPoint([left, right], 5, .09, .32)).toBeNull();
		const fullWidth = confirmedMaterialRegion({ ...material, bbox: [.4, .25, .65, .3] }, translate, columns);
		expect(fullWidth?.hitRect).toBeUndefined();
	});
	it('formats numbered equations and keeps figure and table numbering', () => {
		expect(materialLabel({ ...material, label: 'Eq. (8)' }, translate)).toBe('Eq. (8)');
		expect(materialLabel({ ...material, label: '（8）' }, translate)).toBe('Eq. (8)');
		expect(materialLabel({ ...material, kind: 'figure', label: 'Fig. 4' }, translate)).toBe('Figure 4');
		expect(materialLabel({ ...material, kind: 'table', label: 'Table 5' }, translate)).toBe('Table 5');
	});
	it('shows each table number once and retains translated descriptions and numerical cells', () => {
		const table = { ...material, kind: 'table' as const, label: 'TABLE II — Displacement', caption_translation: '表 II：加载时的位移',
			translation: 'TABLE II\n| Trial | Value |\n| --- | --- |\n| 1 | 5 |\n5\nPage 5' };
		const display = translatedTableDisplay(table);
		expect(materialLabel(display.label, translate)).toBe('Table II');
		expect(display.text).toBe('| Trial | Value |\n| --- | --- |\n| 1 | 5 |');
		expect(display.caption).toBe('加载时的位移');
		expect(translatedTableDisplay({ ...table, caption: '', caption_translation: '' }).caption).toBe('Displacement');
		expect(translatedTableDisplay({ ...table, label: 'Table 2', caption: '', caption_translation: '' }).caption).toBe('');
	});
});
