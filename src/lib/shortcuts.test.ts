import { describe, expect, it } from 'vitest';
import { matchShortcut, Shortcut } from './shortcuts';

const event = (fields: Partial<KeyboardEvent>): KeyboardEvent => ({
	key: '', code: '', ctrlKey: false, metaKey: false, shiftKey: false, altKey: false,
	isComposing: false, repeat: false, defaultPrevented: false, keyCode: 0,
	...fields
}) as KeyboardEvent;

describe('application shortcuts', () => {
	it.each(['Backspace', 'Delete'])('deletes the chat with either advertised %s binding', key => {
		for (const modifier of ['ctrlKey', 'metaKey']) {
			expect(matchShortcut(event({ key, shiftKey: true, [modifier]: true }))).toBe(Shortcut.DELETE_CHAT);
		}
		expect(matchShortcut(event({ key, ctrlKey: true }))).toBeUndefined();
	});
	it('recognizes shifted semicolon without stealing ordinary typing', () => {
		expect(matchShortcut(event({ key: ':', code: 'Semicolon', ctrlKey: true, shiftKey: true })))
			.toBe(Shortcut.COPY_LAST_CODE_BLOCK);
		expect(matchShortcut(event({ key: ':', code: 'Semicolon', shiftKey: true }))).toBeUndefined();
	});
	it('keeps the focus and close shortcuts distinct', () => {
		expect(matchShortcut(event({ key: 'Escape', shiftKey: true }))).toBe(Shortcut.FOCUS_INPUT);
		expect(matchShortcut(event({ key: 'Escape' }))).toBe(Shortcut.CLOSE_MODAL);
	});
	it.each(['Shift', 'Control', 'Meta', 'Alt'])('does not execute a shortcut on the %s modifier itself', key => {
		for (const modifiers of [
			{ shiftKey: true }, { ctrlKey: true }, { metaKey: true }, { altKey: true },
			{ ctrlKey: true, shiftKey: true }, { metaKey: true, shiftKey: true }
		]) expect(matchShortcut(event({ key, ...modifiers }))).toBeUndefined();
	});
	it.each(['a', 'c', 'v', 'x', 'z', 'y', 'ArrowLeft', 'ArrowRight', 'Home', 'End', 'Enter'])(
		'leaves editor gesture %s available', key => {
			for (const modifiers of [{ shiftKey: true }, { ctrlKey: true }, { metaKey: true }]) {
				expect(matchShortcut(event({ key, ...modifiers }))).toBeUndefined();
			}
		}
	);
	it.each([{ isComposing: true }, { keyCode: 229 }, { repeat: true }, { defaultPrevented: true }, { altKey: true }])('ignores composing, consumed, repeated and unrelated modifier events: %j', fields => {
		expect(matchShortcut(event({ key: 'k', ctrlKey: true, ...fields }))).toBeUndefined();
	});
});
