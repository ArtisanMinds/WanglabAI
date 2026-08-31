import { describe, expect, it } from 'vitest';

import { buildModelSelectorItems } from './catalog';

describe('model selector catalog', () => {
	it('preserves model identity while creating selector rows', () => {
		const model = { id: 'gpt-5', name: 'GPT-5', tags: [{ name: 'OpenAI' }] };
		const rows = buildModelSelectorItems([model]);

		expect(rows).toEqual([{ value: 'gpt-5', label: 'GPT-5', model }]);
		expect(rows[0].model).toBe(model);
	});
});
