import { describe, expect, it, vi } from 'vitest';
import { utils } from 'xlsx';

import { excelToTable } from './excelToTable';

// Keep the Node test focused on worksheet coordinates and the escaped renderer output.
vi.mock('dompurify', () => ({ default: { sanitize: (html: string) => html } }));

describe('spreadsheet preview coordinates', () => {
	it.each([
		{ origin: 'A1', columns: ['A', 'B'], rows: [1, 2] },
		{ origin: 'C5', columns: ['C', 'D'], rows: [5, 6] },
		{ origin: 'AA9', columns: ['AA', 'AB'], rows: [9, 10] }
	])('keeps cell labels for a worksheet starting at $origin', async ({ origin, columns, rows }) => {
		const worksheet = utils.sheet_add_aoa(
			{},
			[
				['<heading>', 42],
				['value', null]
			],
			{ origin }
		);
		const start = utils.decode_cell(origin);
		worksheet['!ref'] = utils.encode_range({
			s: start,
			e: { r: start.r + 1, c: start.c + 1 }
		});
		const result = await excelToTable(worksheet);

		expect(result.rowCount).toBe(2);
		expect(result.colCount).toBe(2);
		expect(
			[...result.html.matchAll(/<th class="excel-col-hdr">(.*?)<\/th>/g)].map((match) => match[1])
		).toEqual(columns);
		expect(
			[...result.html.matchAll(/<td class="excel-row-num">(.*?)<\/td>/g)].map((match) =>
				Number(match[1])
			)
		).toEqual(rows);
		expect(result.html).toContain('&lt;heading&gt;');
		expect(result.html).toContain('<td class="excel-num">42</td>');
		expect(result.html).toContain('<td>&nbsp;</td>');
	});

	it('renders an empty worksheet without a declared range', async () => {
		expect(await excelToTable({})).toEqual({
			html: '<table><tbody><tr><td>&nbsp;</td></tr></tbody></table>',
			rowCount: 0,
			colCount: 0
		});
	});
});
