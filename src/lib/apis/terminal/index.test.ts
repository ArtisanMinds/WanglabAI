import { describe, expect, it } from 'vitest';

import { normalizeTerminalProcessLog } from './index';

describe('normalizeTerminalProcessLog', () => {
	it('preserves native sequence protocol pages', () => {
		const page = normalizeTerminalProcessLog(
			{
				id: 'process-1',
				status: 'running',
				output: [{ seq: 12, type: 'stdout', data: 'ok\n' }],
				next_seq: 12,
				oldest_seq: 7,
				lossy: false
			},
			11
		);

		expect(page.protocol).toBe('seq');
		expect(page.output).toEqual([{ seq: 12, type: 'stdout', data: 'ok\n' }]);
		expect(page.next_seq).toBe(12);
		expect(page.oldest_seq).toBe(7);
		expect(page.lossy).toBe(false);
		expect(page.next_offset).toBeNull();
	});

	it('maps legacy offsets to zero-based sequence numbers', () => {
		const page = normalizeTerminalProcessLog(
			{
				output: [
					{ type: 'stdout', data: 'b\n' },
					{ type: 'stderr', data: 'c\n' }
				],
				next_offset: 3,
				truncated: false
			},
			0
		);

		expect(page.protocol).toBe('offset');
		expect(page.output.map((entry) => entry.seq)).toEqual([1, 2]);
		expect(page.next_seq).toBe(2);
		expect(page.next_offset).toBe(3);
		expect(page.lossy).toBe(false);
	});

	it('keeps offset pages with a lossy flag on the offset protocol', () => {
		const page = normalizeTerminalProcessLog(
			{
				output: [{ type: 'stdout', data: 'tail\n' }],
				next_offset: 5,
				lossy: true
			},
			3,
			4
		);

		expect(page.protocol).toBe('offset');
		expect(page.output).toEqual([{ seq: 4, type: 'stdout', data: 'tail\n' }]);
		expect(page.next_offset).toBe(5);
		expect(page.lossy).toBe(true);
	});

	it('marks a legacy tail gap as lossy', () => {
		const page = normalizeTerminalProcessLog(
			{
				output: [
					{ type: 'stdout', data: 'recent-1\n' },
					{ type: 'stdout', data: 'recent-2\n' }
				],
				next_offset: 10,
				truncated: true
			},
			2
		);

		expect(page.output.map((entry) => entry.seq)).toEqual([3, 4]);
		expect(page.next_offset).toBe(10);
		expect(page.lossy).toBe(true);
	});

	it('resets the protocol cursor without moving display sequences backwards after log rotation', () => {
		const page = normalizeTerminalProcessLog(
			{
				output: [{ type: 'stdout', data: 'new generation\n' }],
				next_offset: 1,
				truncated: false
			},
			99,
			40
		);

		expect(page.output[0]?.seq).toBe(100);
		expect(page.next_seq).toBe(100);
		expect(page.next_offset).toBe(1);
		expect(page.cursor_reset).toBe(true);
		expect(page.lossy).toBe(true);
	});
});
