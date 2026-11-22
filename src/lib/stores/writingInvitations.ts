import { writable } from 'svelte/store';
import type { Socket } from 'socket.io-client';
import { projectInvitations, respondToInvitation, type WritingInvitation, type WritingInvitationDecision } from '$lib/apis/library/writing';

export const writingInvitationsContext = Symbol('writing-invitations');

export function createWritingInvitations(
	onError: (reason: unknown) => void,
	onDecision: (decision: WritingInvitationDecision) => void = () => {}
) {
	const items = writable<WritingInvitation[]>([]);
	let active: { id: string; loading: boolean; invalidated: boolean; resolved: Set<string> } | undefined;
	// Open writing views re-check project access when sharing changes, so removed collaborators lose it at once.
	const accessListeners = new Set<() => void>();

	async function refresh() {
		const request = active;
		if (!request || request.loading) return;
		request.loading = true;
		try {
			do {
				request.invalidated = false;
				const result = await projectInvitations(localStorage.token);
				if (request === active && !request.invalidated) {
					items.set(result.items.filter((item) => !request.resolved.has(item.id)));
				}
			} while (request === active && request.invalidated);
		} catch (reason) {
			if (request === active) onError(reason);
		} finally {
			request.loading = false;
			request.resolved.clear();
		}
	}

	function setAccount(id: string | undefined) {
		if (active?.id === id) return;
		active = id ? { id, loading: false, invalidated: false, resolved: new Set() } : undefined;
		items.set([]);
		void refresh();
	}
	function resolve(id: string) {
		if (active?.loading) active.resolved.add(id);
		items.update((list) => list.filter((item) => item.id !== id));
	}
	async function respond(id: string, action: 'accept' | 'reject') {
		const result = await respondToInvitation(localStorage.token, id, action).catch((reason) => {
			// 404 means the owner withdrew it, the project was deleted, or the account left the group.
			if (reason?.status === 404) resolve(id);
			throw reason;
		});
		resolve(id);
		return result;
	}
	function onChange({ invitation_id, decision }: { invitation_id?: string; decision?: WritingInvitationDecision }) {
		if (!active) return;
		accessListeners.forEach((listener) => listener());
		if (decision) onDecision(decision);
		if (invitation_id) resolve(invitation_id);
		else {
			if (active.loading) active.invalidated = true;
			void refresh();
		}
	}
	function watchSocket(connection: Socket) {
		let disconnected = false;
		const onDisconnect = () => { disconnected = true; };
		const onConnect = () => {
			if (disconnected) onChange({});
			disconnected = false;
		};
		connection.on('writing-invitations', onChange);
		connection.on('disconnect', onDisconnect);
		connection.on('connect', onConnect);
		return () => {
			connection.off('writing-invitations', onChange);
			connection.off('disconnect', onDisconnect);
			connection.off('connect', onConnect);
		};
	}

	function onAccessChange(listener: () => void) {
		accessListeners.add(listener);
		return () => accessListeners.delete(listener);
	}

	return { subscribe: items.subscribe, setAccount, refresh, resolve, respond, watchSocket, onAccessChange };
}

export type WritingInvitations = ReturnType<typeof createWritingInvitations>;
