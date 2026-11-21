type Span = { kind: 'text' | 'math' | 'keyword'; value: string };
const control = /^(?:if|then|else|while|for|do|end|return|break|continue|input|output|require|ensure|repeat|until)$/i;
const mathSyntax = /\\[A-Za-z]+|[\p{L}\d}][_\^](?:\{|\*|\w)|[←→≤≥∈∅]/u;

// Keep balanced TeX arguments together (even when they contain words). Outside them,
// words and function names belong to the algorithm, and only notation goes to KaTeX.
function spans(line: string): Span[] {
	const out: Span[] = [];
	function plain(value: string) {
		if (!value) return;
		const kind = control.test(value) ? 'keyword' : 'text';
		if (kind === 'text' && out.at(-1)?.kind === 'text') out[out.length - 1].value += value;
		else out.push({ kind, value });
	}
	function bare(value: string) {
		let start = 0, depth = 0;
		function formula(end: number) {
			const run = value.slice(start, end);
			if (mathSyntax.test(run)) {
				const trimmed = run.trim();
				plain(run.slice(0, run.indexOf(trimmed)));
				out.push({ kind: 'math', value: trimmed.replace(/([_^])([a-zA-Z]{2,})/g, '$1{\\mathrm{$2}}') });
				plain(run.slice(run.indexOf(trimmed) + trimmed.length));
			} else plain(run);
		}
		for (const match of value.matchAll(/\\(?:[a-zA-Z]+|.)|[{}]|[\p{Script=Han}]+|[a-zA-Z]{2,}(?:_[a-zA-Z]+)*/gu)) {
			const word = match[0], i = match.index!;
			if (word === '{') depth++;
			else if (word === '}') depth = Math.max(0, depth - 1);
			else if (!depth && !word.startsWith('\\') && !/[_^]/.test(value[i - 1] ?? '')) {
				formula(i); plain(word); start = i + word.length;
			}
		}
		formula(value.length);
	}
	let start = 0;
	for (const m of line.matchAll(/\$\$([^$]+?)\$\$|(?<!\\)\$([^$]+?)(?<!\\)\$|\\\(([\s\S]+?)\\\)|\\\[([\s\S]+?)\\\]/g)) {
		bare(line.slice(start, m.index));
		out.push({ kind: 'math', value: (m[1] || m[2] || m[3] || m[4]).trim() });
		start = m.index! + m[0].length;
	}
	bare(line.slice(start));
	return out;
}

export function algorithmRows(source: string) {
	const text = source.trim().replace(/^(`{3,}|~{3,})[^\n]*\n([\s\S]*?)\n\1\s*$/, '$2');
	return text.replace(/\t/g, '    ').split(/\r?\n/).filter(line => line.trim()).map((line, index) => {
		const step = /^(\s*)(\d{1,4})(?:[.):](?=\s|$)|(?=\s))(\s*)(.*)$/.exec(line);
		const heading = !index && /^(?:Algorithm\b|算法)\s*[A-Z]?\d+[.:：]?\s*/i.exec(line.trim());
		const body = step ? step[4] : heading ? line.trim().slice(heading[0].length) : line.trimStart();
		// The first space separates the printed number from the instruction.
		const indent = step ? step[1].length + Math.max(0, step[3].length - 2) : line.length - line.trimStart().length;
		return { number: step?.[2], heading: !!heading, indent, parts: spans(body) };
	}).filter(row => row.parts.length);
}
