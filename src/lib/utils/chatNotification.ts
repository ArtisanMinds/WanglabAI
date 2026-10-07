import { Lexer, walkTokens } from 'marked';
import { snippetText } from './chatSearch';

/** Completion toasts are compact plain text, including for image-only replies. */
export function completionNotificationContent(content: string, fallback: string, imageComplete: string): string {
	let hasImage = false;
	const tokens = Lexer.lex(content);
	walkTokens(tokens, token => {
		if (token.type === 'image') hasImage = true;
	});
	return hasImage ? imageComplete : snippetText(tokens).replace(/\s+/g, ' ').trim().slice(0, 280) || fallback;
}
