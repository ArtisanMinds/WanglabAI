import { describe, expect, it } from 'vitest';
import { INITIALS_AVATAR_COLOR } from '$lib/utils/avatar';
import { presenceColor, writingActorColors } from './WritingPresence';

describe('writing presence colors', () => {
	it('uses the shared initials avatar yellow for the owner', () => {
		expect(presenceColor(0)).toContain(INITIALS_AVATAR_COLOR);
	});

	it('assigns thirteen separate member hues and wraps without the owner color', () => {
		const colors = Array.from({length: 13}, (_, index) => presenceColor(index + 1));
		expect(new Set(colors).size).toBe(13);
		expect(colors).not.toContain(presenceColor(0));
		expect(colors.slice(0, 3).map(color => color.match(/^hsl\((\d+)/)?.[1])).toEqual(['174', '9', '238']);
		expect(presenceColor(14)).toBe(colors[0]);
		expect(presenceColor(15)).toBe(colors[1]);
	});

	it('colours history writers like presence and keeps each writer of one change distinct', () => {
		const peers = [{ id: 'bob', name: 'Bob', color: 4, position: null }];
		const colors = writingActorColors(['owner', 'bob', 'carol', 'dave'], 'owner', peers);
		expect(colors.get('owner')).toBe(presenceColor(0));
		expect(colors.get('bob')).toBe(presenceColor(4));
		expect(new Set(colors.values()).size).toBe(4);
		expect(writingActorColors(['carol'], 'owner', []).get('carol')).toBe(writingActorColors(['carol'], 'owner', []).get('carol'));
	});
});
