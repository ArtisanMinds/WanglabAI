import { describe, expect, it } from 'vitest';
import { Marked } from 'marked';
import scientificScriptExtension from './scientific-script-extension';
import markedKatexExtension from './katex-extension';
import { linkLibraryCitations } from '../libraryReferences';

const scientific = new Marked(markedKatexExtension({ throwOnError: false }), scientificScriptExtension());
const inlineTokens = (content: string) => (scientific.lexer(content)[0] as { tokens: any[] }).tokens;

describe('Library scientific script tokens', () => {
	it('renders a complete numeric script inside the reference link as one semantic token', () => {
		const content = linkLibraryCitations('Prior work<sup>28</sup>–<sup>31</sup>.', new Set([28, 29, 30, 31]), [], '', ['superscript']);
		const link = inlineTokens(content).find(token => token.type === 'link');
		expect(link.href).toBe('#ref-28–31');
		expect(link.tokens).toEqual([{type:'scientificScript',raw:'<sup>28–31</sup>',tag:'sup',text:'28–31'}]);
	});
	it('uses the restricted token only for complete numeric sup/sub wrappers', () => {
		expect(inlineTokens('CO<sub>2</sub> and x<sup>2</sup>').filter(token=>token.type==='scientificScript').map(token=>[token.tag,token.text])).toEqual([['sub','2'],['sup','2']]);
		for (const html of ['<sup onmouseover="alert(1)">54</sup>', '<sup><img src=x onerror=alert(1)>54</sup>', '<sup>54<script>alert(1)</script></sup>', '<sup>54</sup onclick="alert(1)">', '<sup>word</sup>']) {
			expect(inlineTokens(html).some(token=>token.type==='scientificScript')).toBe(false);
		}
	});
	it('preserves code and formula tokens and leaves ordinary chat HTML policy intact', () => {
		const tokens=inlineTokens('`<sup>54</sup>` and $x^{2}+[28]$.');
		expect(tokens.some(token=>token.type==='codespan'&&token.raw==='`<sup>54</sup>`')).toBe(true);
		expect(tokens.some(token=>token.type==='inlineKatex'&&token.text==='x^{2}+[28]')).toBe(true);
		expect(tokens.some(token=>token.type==='scientificScript')).toBe(false);
		expect((new Marked().lexer('Prior<sup>54</sup>')[0] as any).tokens.some(token=>token.type==='scientificScript')).toBe(false);
	});
});
