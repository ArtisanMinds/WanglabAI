import { readable } from 'svelte/store';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import Capabilities from './Capabilities.svelte';

describe('model input, output and image settings', () => {
	it.each([false, true])('excludes session tools for image model=%s', (imageModel) => {
		const capabilities = { is_image_model: imageModel };
		const { body } = render(Capabilities, {
			props: { capabilities },
			context: new Map([['i18n', readable({ t: (key: string) => key })]])
		});
		for (const label of ['Input Modalities', 'Output Modalities', 'Image Options']) {
			expect(body).toContain(label);
		}
		for (const label of ['Capabilities', 'Web Search', 'Web fetch']) {
			expect(body).not.toContain(label);
		}
		expect(capabilities).not.toHaveProperty('web_fetch');
		expect(capabilities).not.toHaveProperty('web_search');
	});
});
