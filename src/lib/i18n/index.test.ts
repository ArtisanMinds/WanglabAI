import { afterEach, describe, expect, it, vi } from 'vitest';
import i18next from 'i18next';
import { changeLanguage, getLanguages, initI18n } from './index';

afterEach(() => {
	vi.restoreAllMocks();
	vi.unstubAllGlobals();
});

describe('supported interface languages', () => {
	it('limits detected and cached languages to the settings choices', async () => {
		vi.stubGlobal('document', { documentElement: { setAttribute: vi.fn() } });
		const init = vi.spyOn(i18next, 'init').mockResolvedValue(i18next.t);
		initI18n('fr-FR');
		expect(init).toHaveBeenCalledWith(expect.objectContaining({
			supportedLngs: (await getLanguages()).map((language) => language.code),
			fallbackLng: { zh: ['zh-CN'], default: ['en-US'] }
		}));
		const detection = init.mock.calls[0][0]?.detection;
		expect(typeof detection?.convertDetectedLanguage).toBe('function');
		if (typeof detection?.convertDetectedLanguage === 'function') {
			expect(detection.convertDetectedLanguage('fr-FR')).toBe('en-US');
			expect(detection.convertDetectedLanguage('zh-TW')).toBe('zh-CN');
		}
	});

	it.each([
		['en-GB', 'en-US'],
		['zh-TW', 'zh-CN'],
		['zh_CN', 'zh-CN'],
		['fr-FR', 'en-US']
	])('normalizes %s to %s for the interface and document', async (requested, expected) => {
		const setAttribute = vi.fn();
		vi.stubGlobal('document', { documentElement: { setAttribute } });
		const change = vi.spyOn(i18next, 'changeLanguage').mockResolvedValue(i18next.t);
		await changeLanguage(requested);
		expect(change).toHaveBeenCalledWith(expected);
		expect(setAttribute).toHaveBeenCalledWith('lang', expected);
	});
});
