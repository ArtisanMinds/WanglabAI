import { createInstance } from 'i18next';
import { describe, expect, it } from 'vitest';
import type { Lint } from '$lib/apis/library/writing';
import zh from '$lib/i18n/locales/zh-CN/translation.json';
import en from '$lib/i18n/locales/en-US/translation.json';
import { describeTexLint, texDiagnostics, texLintCorrections, texLintRange } from './libraryTex';

const article: Lint = {
	rule: 'EN_A_VS_AN',
	kind: 'Grammar',
	span: { char_start: 58, char_end: 60 },
	line: 4,
	column: 9,
	message: "Use 'a' instead of 'an' if the following word doesn't start with a vowel sound, e.g. 'a sentence', 'a university'.",
	suggestions: ['a'],
	matched_text: 'an'
};

describe('LanguageTool proofreading', () => {
	it('locates the reported span in Unicode and CRLF source', () => {
		const source = [
			'\\documentclass{article}',
			'\\begin{document}',
			'% 中文😀',
			'this is an test test.',
			'\\end{document}'
		].join('\r\n');
		const start = source.indexOf('an test');
		expect(texLintRange(source, article)).toEqual({ start, end: start + 2 });
		expect(texLintRange(source.replace('an test', 'a test'), article)).toBeNull();
	});

	it('preserves native replacements, whitespace and deletions', () => {
		expect(
			texLintCorrections({
				...article,
				suggestions: ['a', 'However,', ' ', '', 'data: “final”']
			})
		).toEqual([
			{ text: 'a', label: 'Replace with “{{text}}”' },
			{ text: 'However,', label: 'Replace with “{{text}}”' },
			{ text: ' ', label: 'Replace with “{{text}}”' },
			{ text: '', label: 'Delete' },
			{ text: 'data: “final”', label: 'Replace with “{{text}}”' }
		]);
	});

	it('does not offer a replacement that cuts across a TeX command', () => {
		expect(
			texLintCorrections({
				...article,
				rule: 'ENGLISH_WORD_REPEAT_RULE',
				matched_text: 'The \\textbf{the',
				suggestions: ['The']
			})
		).toEqual([]);
	});

	it('localizes known explanations and falls back to the original message', async () => {
		const translations = createInstance();
		await translations.init({
			lng: 'zh-CN',
			fallbackLng: 'en-US',
			resources: { 'zh-CN': { translation: zh }, 'en-US': { translation: en } }
		});
		expect(describeTexLint(article, translations)).toEqual({
			title: '语法',
			message: '后面的单词以辅音开头时，请用“a”。'
		});
		expect(describeTexLint({
			...article,
			message: "Use <suggestion>An</suggestion> instead of 'A' if the following word starts with a vowel sound, e.g. 'an article', 'an hour'."
		}, translations)).toEqual({
			title: '语法',
			message: '后面的单词以元音开头时，请用“An”。'
		});
		expect(describeTexLint({
			...article, rule: 'COMMA_PARENTHESIS_WHITESPACE', kind: 'Punctuation',
			message: 'Put a space after the comma, but not before the comma.'
		}, translations)).toEqual({ title: '标点', message: '请把空格放在逗号后面。' });
		expect(describeTexLint({
			...article, rule: 'MORFOLOGIK_RULE_EN_US', kind: 'Spelling', message: 'Possible spelling mistake found.'
		}, translations)).toEqual({ title: '拼写', message: '这个单词可能拼写有误。' });
		expect(describeTexLint({
			...article, rule: 'WHITESPACE_RULE', kind: 'Typography', message: 'Possible typo: you repeated a whitespace'
		}, translations)).toEqual({ title: '排版', message: '这里可能多了一个空格。' });
		expect(describeTexLint({
			...article, rule: 'UNKNOWN_RULE', kind: 'Style', message: 'Original English message.'
		}, translations)).toEqual({ title: '文体', message: 'Original English message.' });
		await translations.changeLanguage('en-US');
		expect(describeTexLint(article, translations)).toEqual({
			title: 'Grammar',
			message: article.message
		});
	});
});

describe('TeX diagnostics', () => {
	it('reports only the final TeX pass and the latest run of each bibliography', () => {
		const log = [
			'Latexmk: applying rule \'xelatex\'...',
			'This is XeTeX, Version 3.141592653-2.6-0.999996 (TeX Live 2024) (preloaded format=xelatex)',
			'(./main.tex',
			'LaTeX Warning: Citation `knuth\' on page 1 undefined on input line 7.',
			')',
			'This is BibTeX, Version 0.99d (TeX Live 2024)',
			'The top-level auxiliary file: main.aux',
			'Warning--empty journal in knuth',
			'This is BibTeX, Version 0.99d (TeX Live 2024)',
			'The top-level auxiliary file: appendix.aux',
			'Warning--empty year in lamport',
			'This is XeTeX, Version 3.141592653-2.6-0.999996 (TeX Live 2024) (preloaded format=xelatex)',
			'(./main.tex',
			'LaTeX Warning: Reference `fig:plot\' on page 2 undefined on input line 12.',
			')',
			'This is BibTeX, Version 0.99d (TeX Live 2024)',
			'The top-level auxiliary file: main.aux',
			'This is XeTeX, Version 3.141592653-2.6-0.999996 (TeX Live 2024) (preloaded format=xelatex)',
			'(./main.tex',
			'./main.tex:4: Undefined control sequence.',
			'l.4 \\foo',
			')'
		].join('\n');
		expect(texDiagnostics(log, ['main.tex', 'refs.bib']).map(({ severe, path, line, message }) => [severe, path, line, message]))
			.toEqual([
				[true, 'main.tex', 4, 'Undefined control sequence.'],
				[false, '', 0, 'empty year in lamport']
			]);
	});
});
