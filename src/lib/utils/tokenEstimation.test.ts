import { describe, expect, it } from 'vitest';
import { formatTokenCount } from './tokenEstimation';

describe('compact token display', () => {
	it.each([
		[0, '0'], [517, '517'], [999, '999'], [1_000, '1K'],
		[12_240, '12.2K'], [517_000, '517K'], [999_499, '999K'],
		[999_500, '1M'], [1_230_000, '1.2M'], [123_456_789, '123M'],
		[null, '0'], ['12240', '12.2K'], [NaN, '—']
	])('displays %s as %s', (value, expected) => {
		expect(formatTokenCount(value)).toBe(expected);
	});
});
