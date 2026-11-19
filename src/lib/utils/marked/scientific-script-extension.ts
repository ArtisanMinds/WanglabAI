import type { TokenizerExtension } from 'marked';

/** A complete numeric script has no HTML attributes or child markup to execute. */
export default function scientificScriptExtension() {
	const script: TokenizerExtension = {
		name: 'scientificScript',
		level: 'inline',
		start: (source) => source.search(/<(?:sup|sub)>/i),
		tokenizer(source) {
			const match = /^<(sup|sub)>([0-9⁰¹²³⁴⁵⁶⁷⁸⁹+−⁻.,，;；–—() \t-]{1,200})<\/\1>/i.exec(source);
			if (match && /[0-9⁰¹²³⁴⁵⁶⁷⁸⁹]/.test(match[2])) {
				return { type: 'scientificScript', raw: match[0], tag: match[1].toLowerCase(), text: match[2] };
			}
		}
	};
	return { extensions: [script] };
}
