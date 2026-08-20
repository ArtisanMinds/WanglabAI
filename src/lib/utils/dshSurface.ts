/**
 * The native DSH web entry emits this message only after its plugin graph and
 * renderer have mounted.  A document `load` event is intentionally not
 * treated as readiness: an authenticated proxy can successfully load an HTML
 * error page (401/403/5xx) as well.
 */
export const DSH_READY_MESSAGE = 'wangh:dsh:ready';
export const DSH_WORKSPACE_INTENT_KEY = 'wangh.openWorkspace';

export function requestDshWorkspace(storage: Pick<Storage, 'setItem'>): void {
	storage.setItem(DSH_WORKSPACE_INTENT_KEY, '1');
}

export function consumeDshWorkspaceRequest(
	storage: Pick<Storage, 'getItem' | 'removeItem'>
): boolean {
	if (storage.getItem(DSH_WORKSPACE_INTENT_KEY) !== '1') return false;
	storage.removeItem(DSH_WORKSPACE_INTENT_KEY);
	return true;
}

export function isDshReadyMessage(
	event: Pick<MessageEvent, 'origin' | 'source' | 'data'>,
	expectedOrigin: string,
	frameWindow: MessageEventSource | null
): boolean {
	if (event.origin !== expectedOrigin || event.source !== frameWindow) return false;
	const data = event.data;
	return (
		typeof data === 'object' &&
		data !== null &&
		(data as { type?: unknown }).type === DSH_READY_MESSAGE
	);
}
