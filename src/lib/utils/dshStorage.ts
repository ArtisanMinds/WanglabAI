/**
 * Browser storage written by the embedded DSH surface for one WanglabAI user.
 *
 * The backend injects `window.__DSH_STORAGE_NAMESPACE__ = "wangh:<user_id>:<chat_id>"`
 * (backend/open_webui/routers/dsh_web.py, `DshChatContext.storage_namespace`), and DSH
 * stores each persisted name as `dsh.<namespace>.<name without its "dsh." root>`
 * (wangh/dsh/packages/client/store/src/index.ts `persistenceName`, and
 * client/connection/src/client/embed.ts `dshStorageKey`). Every key of one user
 * therefore starts with `dsh.wangh:<user_id>:`.
 */
export function dshUserStoragePrefix(userId: string): string {
	return `dsh.wangh:${userId}:`;
}

/**
 * Remove the drafts and view preferences DSH saved for one user, leaving other
 * users' namespaces and all non-DSH keys untouched.
 * @param userId - id of the user who is signing out.
 * @param storage - storage to clean; the browser localStorage by default.
 * @returns the number of removed keys.
 */
export function clearDshUserStorage(
	userId: string | null | undefined,
	storage: Storage | undefined = typeof localStorage === 'undefined' ? undefined : localStorage
): number {
	const id = typeof userId === 'string' ? userId.trim() : '';
	if (id === '' || storage === undefined) return 0;
	const prefix = dshUserStoragePrefix(id);
	try {
		const keys: string[] = [];
		for (let index = 0; index < storage.length; index += 1) {
			const key = storage.key(index);
			if (key?.startsWith(prefix)) keys.push(key);
		}
		for (const key of keys) storage.removeItem(key);
		return keys.length;
	} catch {
		// Storage can be unavailable (privacy mode, quota errors); sign-out must still proceed.
		return 0;
	}
}
