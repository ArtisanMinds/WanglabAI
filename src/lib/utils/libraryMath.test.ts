import { describe, expect, it } from 'vitest';
import { marked } from 'marked';
import katex from 'katex';
import markedKatexExtension from './marked/katex-extension';
import { isBareLatex, normalizeMath, tagEquationNumber } from './libraryMath';

marked.use(markedKatexExtension({ throwOnError: false }));

/** Formulas the renderer finds, KaTeX errors, and math-looking text it leaves unrendered. */
function render(markdown: string) {
	const formulas: { text: string; display: boolean }[] = []; const errors: string[] = []; const leftovers: string[] = [];
	const walk = (tokens: any[]) => {
		for (const token of tokens) {
			if (token.type === 'inlineKatex' || token.type === 'blockKatex') {
				formulas.push({ text: token.text, display: token.displayMode });
				try { katex.renderToString(token.text, { displayMode: token.displayMode, throwOnError: true }); }
				catch (error) { errors.push((error as Error).message); }
			} else if (!token.tokens && typeof token.text === 'string' && /\$|\\\(|\\\[|\\frac|\\mathbf|\\tag/.test(token.text)) {
				leftovers.push(token.text);
			}
			if (token.tokens) walk(token.tokens);
			if (token.items) walk(token.items);
		}
	};
	walk(marked.lexer(markdown));
	return { formulas, errors, leftovers };
}

// Shapes taken from AI-guide translations of a two-column robotics paper.
const samples: [string, string, number][] = [
	['\\[\ninv\\_cond(\\mathcal{O}_{\\mathbf{wm}})=\\frac{\\sigma_{\\min}}{\\sigma_{\\max}}\\tag{61}\n\\]', '', 1],
	['$$e_r(s) = \\frac{|\\theta_{\\mathrm{est}}(s) - \\theta_g(s)|}{sL} \\cdot 100 \\tag{65}$$', '', 1],
	['$$\\mathbf{P} = \\begin{bmatrix} 0.7 & 0.15 \\\\ 0.15 & 0.7 \\end{bmatrix}. \\qquad (66)$$', '', 1],
	['\\dot{\\mathbf{m}}(t) = \\mathbf{f}(\\mathbf{m}(t), \\mathbf{u}(t)) \\tag{1}\n\\mathbf{y}(t) = \\mathbf{h}(\\mathbf{m}(t)) \\tag{2}', 'formula', 2],
	['\\delta\\theta_e = \\mathbf{J}_{\\psi\\mathbf{m}}\\delta\\mathbf{m} \\tag{15}', 'formula', 1],
	['$\\mu_{k-1}^{(j)(i)} = \\frac{p_{ij}\\mu_{k-1}^{(j)}}{\\hat{\\mu}_k^{(i)}}. \\tag{28}$', 'formula', 1],
	['其中 \\(\\Delta\\mu_k^{(j)}\\) 是模型 \\(j\\) 概率的梯度。', 'paragraph', 2],
	['设置似然比阈值 Th$_i$：Th$_0$ = 1.2，Th$_1$ = 0.75。', 'paragraph', 3],
	['其中 $\\mathbf{f}(\\mathbf{m}_k,\\mathbf{u}_k)=\\dot{\\mathbf{m}}(kT_s)$，$T_s$ 为采样时间。', 'paragraph', 2],
	['\\hat{\\mathbf{m}}^{(0)} = \\left[ \\hat m_0^{(0)} \\right]^\\top \\n\\hat{\\mathbf{C}}^{(0)} = \\operatorname{diag}\\left( C_0^{(0)} \\right).', 'formula', 2],
	['23: for i = 0 to r do\n25: 使用 (53) 更新 \\hat{p}_{ij}\n26: p_{ij} = \\frac{\\hat{p}_{ij}}{\\sum_{j=0}^{r}\\hat{p}_{ij}}\n27: end for', 'algorithm', 2]
];

describe('normalizeMath', () => {
	it.each(samples)('renders %#', (text, kind, count) => {
		const result = render(normalizeMath(text, kind));
		expect(result.errors).toEqual([]);
		expect(result.leftovers).toEqual([]);
		expect(result.formulas).toHaveLength(count);
	});

	it('shows numbered and \\[ \\] equations as displays with one tag each', () => {
		const result = render(normalizeMath(samples[3][0], 'formula'));
		expect(result.formulas.every((formula) => formula.display)).toBe(true);
		expect(result.formulas.map((formula) => formula.text.match(/\\tag/g)?.length)).toEqual([1, 1]);
	});

	it('turns printed equation numbers into tags once', () => {
		expect(tagEquationNumber('a = b \\qquad (17)')).toBe('a = b \\tag{17}');
		expect(tagEquationNumber('a = b \\tag{3}')).toBe('a = b \\tag{3}');
		expect(tagEquationNumber('f(x)')).toBe('f(x)');
	});

	it('removes stray and empty display delimiters', () => {
		expect(normalizeMath('$$$$x = 1$$$$')).toBe('$$\nx = 1\n$$');
		expect(normalizeMath('文字 $$ $$ 结束')).toBe('文字  结束');
	});

	it('leaves prose and currency alone', () => {
		expect(normalizeMath('The cost is 5 dollars.')).toBe('The cost is 5 dollars.');
		expect(isBareLatex('We estimate the shape of the robot')).toBe(false);
		expect(isBareLatex('其中 \\alpha 为常数')).toBe(false);
		expect(isBareLatex('x_{k+1} = A x_k')).toBe(true);
	});

	it('keeps coordinates and the neighboring formulas in a saved translation', () => {
		const text = '$B_{xy}$ 表示 $B$ 的 $x$–$y$ 平面分量，$B_{xz}$ 表示 $B$ 的 $x$–$z$ 平面分量；即 $B_{xy} = [B_x, B_y]^{\\mathrm{T}}$。';
		const result = render(normalizeMath(text, 'paragraph'));
		expect(result.errors).toEqual([]);
		expect(result.leftovers).toEqual([]);
		expect(result.formulas.map(({ text }) => text)).toEqual(['B_{xy}', 'B', 'x', 'y', 'B_{xz}', 'B', 'x', 'z', 'B_{xy} = [B_x, B_y]^{\\mathrm{T}}']);
		expect(marked.parse(normalizeMath(text, 'paragraph'))).toContain('x–y 平面分量');
	});

	it('renders the saved actuator and pendulum coordinate pairs as inline math', () => {
		const text = '参数化为 $(\\alpha, \\beta)$。摆的第二对角度自由度为 $(\\varphi, \\theta)$。磁场为 $\\boldsymbol{b}$。';
		const result = render(normalizeMath(text, 'paragraph'));
		expect(result.errors).toEqual([]);
		expect(result.leftovers).toEqual([]);
		expect(result.formulas).toEqual([
			{ text: '(\\alpha, \\beta)', display: false },
			{ text: '(\\varphi, \\theta)', display: false },
			{ text: '\\boldsymbol{b}', display: false }
		]);
	});

	it('keeps an aligned display and the printed number of each row', () => {
		const text = String.raw`\begin{aligned}
a &= b \tag{37}\\
  &= c \tag{38}
\end{aligned}`;
		const normalized = normalizeMath(text, 'formula');
		expect(normalizeMath(normalized, 'formula')).toBe(normalized);
		const result = render(normalized);
		expect(result.errors).toEqual([]);
		expect(result.formulas).toHaveLength(1);
		const html = katex.renderToString(result.formulas[0].text, { displayMode: true, throwOnError: true });
		expect(html).toContain('>37<');
		expect(html).toContain('>38<');
	});

	it('keeps a same-line display intact while recognizing a following display line', () => {
		const result = render('Text $$x = 1$$.\nNext line.\n$$\ny = 2\n$$');
		expect(result.errors).toEqual([]);
		expect(result.leftovers).toEqual([]);
		expect(result.formulas.map(formula => formula.text.trim())).toEqual(['x = 1', 'y = 2']);
	});

	it('normalizes axes around a delimited dash and keeps separately delimited math fragments', () => {
		const text = '在 x$–$y、x$–$z 与 $x_i$−$z^{2}$ 平面内，以及 $x\\text{–}y$ 平面。';
		const normalized = normalizeMath(text, 'paragraph');
		const result = render(normalized);
		expect(result.errors).toEqual([]);
		expect(result.leftovers).toEqual([]);
		expect(result.formulas.map(({ text }) => text)).toEqual(['x', 'y', 'x', 'z', 'x_i', 'z^{2}', 'x\\text{–}y']);
		expect(normalizeMath(normalized, 'paragraph')).toBe(normalized);
	});

	it('does not consume currency as math or skip its neighboring formula', () => {
		const text = 'Costs range from $12.50–$20.00. Measure $x-y$ and $2$.';
		const normalized = normalizeMath(text, 'paragraph');
		expect(normalized).toBe(text);
		const result = render(normalized);
		expect(result.errors).toEqual([]);
		expect(result.formulas.map(({ text }) => text)).toEqual(['x-y', '2']);
		expect(result.leftovers.join('')).toContain('$12.50–$20.00');
	});

	it('keeps algorithm code assignments literal alongside explicit math', () => {
		const text = normalizeMath('4:    x <- weighted_fit(x, p, q)\n5: $x_{k+1} = \\hat{x}_k$', 'algorithm');
		expect(marked.parse(text)).toContain('x &lt;- weighted_fit(x, p, q)');
		const result = render(text);
		expect(result.formulas).toHaveLength(1);
		expect(result.formulas[0].text).toBe('x_{k+1} = \\hat{x}_k');
		expect(result.errors).toEqual([]);
		expect(result.leftovers).toEqual([]);
	});

	it('is stable when applied twice', () => {
		for (const [text, kind] of samples) expect(normalizeMath(normalizeMath(text, kind), kind)).toBe(normalizeMath(text, kind));
	});
});
