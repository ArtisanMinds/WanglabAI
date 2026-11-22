import { StreamLanguage } from '@codemirror/language';
import { stex } from '@codemirror/legacy-modes/mode/stex';

export const texLanguage = StreamLanguage.define({
	name: stex.name,
	languageData: stex.languageData,
	startState: (indent) => ({ mode: stex.startState!(indent), braceDepth: 0 }),
	copyState: (state) => ({ mode: stex.copyState!(state.mode), braceDepth: state.braceDepth }),
	blankLine: (state, indent) => stex.blankLine?.(state.mode, indent),
	token(stream, state) {
		const style = stex.token(stream, state.mode);
		const token = stream.current();
		// sTeX includes `%` when scanning a number. TeX starts a comment there.
		if (style === 'atom' && /^\d/.test(token)) {
			const comment = token.indexOf('%');
			if (comment !== -1) stream.pos = stream.start + comment;
		}
		// sTeX clears command state on blank lines. TeX groups can span paragraphs.
		if (token === '{') state.braceDepth++;
		if (token === '}') {
			if (!state.braceDepth) return 'error';
			state.braceDepth--;
			return 'bracket';
		}
		return style;
	}
});
