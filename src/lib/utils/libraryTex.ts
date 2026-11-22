import type { i18n } from 'i18next';
import type { Lint } from '$lib/apis/library/writing';
import LatexParser from '$lib/components/library/overleaf/latex-log-parser.js';
import BibParser from '$lib/components/library/overleaf/bib-log-parser.js';

// Adapted from PKU Overleaf's latex-log-parser.js, FILE_LINE_ERROR_REGEX and parseFileLineError.
export function texDiagnostics(log: string, paths: string[]) {
	const known = new Set(paths);
	const entries: {path: string; line: number; message: string; raw: string; severe: boolean}[] = [];
	const seen = new Set<string>();
	function add(issue: {file?: string; line?: string | number; message: string; raw: string; level: string}) {
		const path = (issue.file || '').replace(/^(?:\/(?:sources|compile|tmp\/project)\/)?(?:\.\/)?/, '');
		const severe = issue.level === 'error';
		const key = JSON.stringify([severe, path, issue.line, issue.message]);
		if (seen.has(key)) return;
		seen.add(key);
		entries.push({path: known.has(path) ? path : '', line: Number(issue.line) || 0, message: issue.message, raw: issue.raw.trim(), severe});
	}
	// latexmk repeats every pass in its log; earlier passes report references the final pass resolved.
	let tex = '';
	const bibliographies = new Map<string, string>();
	for (const block of log.split(/\r?\n(?=This is (?:XeTeX|pdfTeX|LuaHBTeX|BibTeX, Version))/)) {
		if (block.startsWith('This is BibTeX, Version')) {
			bibliographies.set(/^The top-level auxiliary file: (.+)$/m.exec(block)?.[1] ?? '', block);
		} else if (/^This is (?:XeTeX|pdfTeX|LuaHBTeX)/.test(block) || !tex) {
			tex = block;
		}
	}
	new LatexParser(tex.replace(/^([^./\n][^:\n]*\.\w+):(\d+): /gm, './$1:$2: '), {ignoreDuplicates:true}).parse().all.forEach(add);
	bibliographies.forEach(block => new BibParser(block).parse().all.forEach(add));
	return entries.sort((a,b) => Number(b.severe) - Number(a.severe));
}

export function texErrorSummary(log: string) {
	const lines = log.split(/\r?\n/).map(line => line.trim());
	if (lines.includes('Compilation timed out')) return 'Compilation timed out';
	const fatal = lines.find(line => line.startsWith('! ') || /^(?:LaTeX|Package .+) Error:/.test(line))
		?? lines.find(line => /(?:^|: )(?:error|fatal):/i.test(line));
	if (fatal) return fatal.replace(/^!\s*/, '');
	return lines.length === 1 ? log : 'Compilation failed';
}

export function describeTexLint(lint: Lint, translations: i18n) {
	const title = translations.t('Proofreading category ' + lint.kind, { defaultValue: lint.kind });
	const article = /^Use (?:<suggestion>)?['‘’"]?(an?)['‘’"]?(?:<\/suggestion>)? instead of /i.exec(lint.message);
	const articleMessage = article?.[1].toLowerCase() === 'an'
		? 'Use “{{article}}” before a vowel sound'
		: 'Use “{{article}}” before a consonant sound';
	const message = article && lint.message.includes('vowel sound')
		? translations.t(articleMessage, { article: article[1], defaultValue: lint.message })
		: translations.t(lint.message, { defaultValue: lint.message, keySeparator: false, nsSeparator: false });
	return { title, message };
}

export function texLintRange(source: string, lint: Lint) {
	const { char_start, char_end } = lint.span;
	let start = 0;
	let end = 0;
	let index = 0;
	// The API reports Unicode code points. The editor uses UTF-16 offsets.
	for (const char of source) {
		if (index === char_end) break;
		end += char.length;
		index++;
		if (index === char_start) start = end;
	}
	if (index !== char_end || char_start > char_end || source.slice(start, end) !== lint.matched_text) {
		return null;
	}
	return { start, end };
}

export function texLintCorrections(lint: Lint) {
	// A source span can cross TeX markup. Replacing that span would also remove the markup.
	if (/[\\{}%$&#_^~]/.test(lint.matched_text)) return [];
	return lint.suggestions.map(text => ({ text, label: text === '' ? 'Delete' : 'Replace with “{{text}}”' }));
}

export function focusTexRange(editor: HTMLTextAreaElement, source: string, start: number, end: number) {
	// Textarea values normalize CRLF and CR to LF.
	const startOffset = source.slice(0, start).replace(/\r\n?/g, '\n').length;
	const endOffset = startOffset + source.slice(start, end).replace(/\r\n?/g, '\n').length;
	editor.focus();
	editor.setSelectionRange(startOffset, endOffset);

	// Selecting programmatically does not scroll a textarea. Measure the wrapped source line.
	const style = getComputedStyle(editor);
	const mirror = document.createElement('div');
	Object.assign(mirror.style, {
		position: 'fixed',
		top: '0',
		left: '0',
		visibility: 'hidden',
		boxSizing: 'border-box',
		width: editor.clientWidth + 'px',
		padding: style.padding,
		font: style.font,
		letterSpacing: style.letterSpacing,
		tabSize: style.tabSize,
		whiteSpace: style.whiteSpace,
		overflowWrap: style.overflowWrap
	});
	const text = document.createTextNode(editor.value + '\u200B');
	mirror.append(text);
	editor.after(mirror);
	const range = document.createRange();
	range.setStart(text, startOffset);
	range.setEnd(text, startOffset + 1);
	const { top, bottom } = range.getBoundingClientRect();
	const adjustedTop = top - mirror.getBoundingClientRect().top;
	const adjustedBottom = adjustedTop + bottom - top;
	mirror.remove();
	if (adjustedTop < editor.scrollTop || adjustedBottom > editor.scrollTop + editor.clientHeight) {
		editor.scrollTop = adjustedTop - editor.clientHeight / 3;
	}
}
