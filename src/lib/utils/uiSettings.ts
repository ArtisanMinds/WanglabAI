import { get } from 'svelte/store';
import { updateUserSettings } from '$lib/apis/users';
import { settings } from '$lib/stores';

let pending = 0;
let saved = get(settings);
let ownerToken: string | undefined;
let writes = Promise.resolve(true);

/** Serialize settings changes from the settings panel and embedded conversation. */
export function saveUISettings(updated: Record<string, unknown> = {}): Promise<boolean> {
	const token = localStorage.token;
	if (pending === 0 || ownerToken !== token) {
		saved = get(settings);
		ownerToken = token;
	}
	pending += 1;
	const ui = { ...get(settings), ...updated };
	const delta = { ...updated };
	if (['models', 'pinnedModels', 'modelOrder'].some((key) => Object.hasOwn(delta, key))) {
		delta.modelPreferencesVersion = ui.modelPreferencesVersion;
	}
	settings.set(ui);
	writes = writes.then(async () => {
		try {
			const result = await updateUserSettings(token, { ui: delta });
			if (!result) throw new Error('Settings update failed');
			if (ownerToken === token) saved = ui;
			return true;
		} catch {
			if (get(settings) === ui && localStorage.token === token) settings.set(saved);
			return false;
		} finally {
			pending -= 1;
		}
	});
	return writes;
}
