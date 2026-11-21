import { describe, expect, it } from 'vitest';
import katex from 'katex';
import { algorithmRows } from './libraryAlgorithm';
import { referenceHeading } from './libraryReferences';

describe('printed algorithms and references', () => {
	it('separates the line number, branch text, nested notation and call names', () => {
		const rows = algorithmRows(['```','Algorithm 1: Jerk Computation',
			'3  if exists feasible t_{f_i} then',
			'4      c_i^* \\leftarrow computeRealCandidates(c_{i,left}^{(0)})',
			'5      return No solution can be found!', '```'].join('\n'));
		expect(rows.map(r => r.number)).toEqual([undefined, '3', '4', '5']);
		expect(rows[1].parts.filter(p => p.kind === 'keyword').map(p => p.value)).toEqual(['if','then']);
		const math = rows.flatMap(r => r.parts.filter(p => p.kind === 'math').map(p => p.value));
		expect(math).toContain('t_{f_i}');
		expect(math.join(' ')).not.toMatch(/computeRealCandidates|return|feasible/);
		for (const part of math) katex.renderToString(part, {throwOnError:true});
		expect(rows[2].indent).toBeGreaterThan(rows[1].indent);
	});
	it('leaves mixed-language instructions and an explicit expression intact', () => {
		const [row] = algorithmRows('12: 如果 $k < \\mathrm{size}(Q)$ 则返回 Q');
		expect(row.number).toBe('12');
		expect(row.parts.map(p => p.kind)).toEqual(['text','math','text']);
		expect(row.parts[1].value).toBe('k < \\mathrm{size}(Q)');
	});
	it('uses the printed citation once when its title was omitted', () => {
		const item = {number: 27, label:'27.', page_index:3, text:'27. R. Vaughan, Robot. Auton. Syst. 31, 109 (2000).'};
		expect(referenceHeading(item).heading).toBe(item.text.slice(4));
		expect(referenceHeading({...item,title:'Experiments in automatic flock control'}).structured).toBe(true);
		expect(referenceHeading({...item, number:null, label:'Vaughan 2000'}).number).toBeUndefined();
	});
});
