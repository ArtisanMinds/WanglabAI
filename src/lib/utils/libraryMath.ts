/**
 * Normalizes LaTeX written by models for the Library's Markdown/KaTeX renderer.
 *
 * The renderer reliably handles `$…$` inline and `$$` on their own lines for display math, and
 * allows only one `\tag` per display. Models also write `\( \)`, `\[ \]`, bare formula lines and
 * printed equation numbers such as `\qquad (17)`.
 */

const CJK = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u;
const LATEX = /\\[a-zA-Z]+|[_^]\{|[_^][a-zA-Z0-9]/;
const DISPLAY = /\$\$([\s\S]*?)\$\$/g;

/** A printed equation number at the end of a display formula becomes `\tag{…}`. */
export function tagEquationNumber(formula: string): string {
	if (/\\tag\*?\{/.test(formula)) return formula;
	const match = /^([\s\S]*?)\s*(?:\\qquad|\\quad|~|\\,|\\;|\\ )*\s*\(\s*(\d{1,3}[a-z]?)\s*\)\s*$/.exec(formula);
	if (!match || !match[1].trim() || !/[=<>\\]/.test(match[1])) return formula;
	return `${match[1].replace(/[\s,]*$/, '')} \\tag{${match[2]}}`;
}

const display = (formula: string) => {
	const body = tagEquationNumber(formula.trim());
	// KaTeX accepts one \tag per display: split a list of tagged equations into separate displays.
	const tags = body.match(/\\tag\*?\{[^}]*\}/g) ?? [];
	if (tags.length > 1 && !/\\begin\{/.test(body)) {
		const parts = body.split(/(?<=\\tag\*?\{[^}]*\})\s*(?:\\\\)?\s*/).map((part) => part.trim()).filter(Boolean);
		return parts.map((part) => `$$\n${part}\n$$`).join('\n\n');
	}
	return body ? `$$\n${body}\n$$` : '';
};

/** True when the text is a formula without delimiters (no prose, no CJK). */
export function isBareLatex(text: string): boolean {
	const value = text.trim();
	if (!value || /\$|\\\(|\\\[/.test(value) || CJK.test(value) || !LATEX.test(value)) return false;
	const words = value.replace(/\\[a-zA-Z]+(\{[^}]*\})?/g, ' ').match(/\b[a-zA-Z]{4,}\b/g) ?? [];
	return words.length <= 3;
}

function bareFormula(text: string): string {
	const lines = text.split('\n').map((line) => line.trim()).filter(Boolean);
	const separate = lines.length > 1 && !/\\begin\{/.test(text) && lines.every((line) => /=|\\tag/.test(line));
	return separate ? lines.map(display).join('\n\n') : display(lines.join('\n'));
}

/** Pseudo-code without a code fence: keep its lines and show formula-only steps as math. */
function algorithm(text: string): string {
	return text.split('\n').map((line) => line.trimEnd()).map((line) => {
		const match = /^(\s*\d+[:.)]\s*)(.*)$/.exec(line);
		const [prefix, body] = match ? [match[1], match[2]] : ['', line];
		// A code assignment can contain identifier underscores without being LaTeX.
		if (/(?:<-|←|:=)/.test(body) && !/\\[a-zA-Z]+|\$/.test(body)) return line;
		return prefix + (isBareLatex(body) ? `$${body.trim()}$` : body.includes('$') ? body
			: body.replace(/\\[a-zA-Z]+(?:\{[^{}]*\}|[_^](?:\{[^{}]*\}|\w))*/g, (run) => `$${run}$`));
	}).join('  \n');
}

/**
 * Markdown with math the renderer can show. `kind` is the reader block kind; a `formula` block
 * without delimiters is shown as display math.
 */
export function normalizeMath(text: string, kind = ''): string {
	if (!text) return text;
	// A literal "\n" before a command is a line break the model escaped.
	let value = text.replace(/\r\n?/g, '\n').replace(/\\n(?=\\[a-zA-Z])/g, '\n');
	if ((kind === 'formula' || /\\tag\{/.test(value)) && isBareLatex(value)) return bareFormula(value);
	const single = /^\$(?!\$)([\s\S]+)(?<!\$)\$$/.exec(value.trim());
	if (kind === 'formula' && single && !single[1].includes('$')) return display(single[1]);
	if (kind === 'algorithm' && !value.includes('```')) return algorithm(value);
	value = value
		// \[ … \] → display; \( … \) → inline.
		.replace(/\\\[([\s\S]+?)\\\]/g, (_, body) => `\n\n${display(body)}\n\n`)
		.replace(/\\\(([\s\S]+?)\\\)/g, (_, body) => `$${body.trim()}$`)
		// A numbered equation written inline is a display.
		.replace(/(?<!\$)\$(?!\$)([^$]*?\\tag\*?\{[^}]*\}[^$]*?)\$(?!\$)/g, (_, body) => `\n\n${display(body)}\n\n`)
		// Th$_i$ → $\mathrm{Th}_i$: the renderer needs a boundary before an opening $.
		.replace(/([A-Za-z]{1,12})\$([_^][^$\n]{1,60})\$/g, (_, name, rest) => `$\\mathrm{${name}}${rest}$`)
		// Stray duplicates: $$$$ and empty displays.
		.replace(/\${3,}/g, '$$$$')
		.replace(/\$\$[ \t]*\$\$/g, '');
	// Every remaining $$…$$ stands on its own lines with one \tag each.
	value = value.replace(DISPLAY, (_, body) => `\n\n${display(body)}\n\n`);
	return value.replace(/\n{3,}/g, '\n\n').trim();
}
