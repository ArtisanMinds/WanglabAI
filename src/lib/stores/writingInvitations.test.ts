import { get } from 'svelte/store';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ projectInvitations: vi.fn(), respondToInvitation: vi.fn() }));
vi.mock('$lib/apis/library/writing', () => api);

import { createWritingInvitations } from './writingInvitations';

const invitation = (id: string) => ({ id, project_id: `p-${id}`, project_title: id, owner_id: 'owner', owner_name: 'Owner', group_id: 'g', expires_at: null });

async function store() {
	const invitations = createWritingInvitations(vi.fn());
	invitations.setAccount('user');
	await vi.waitFor(() => expect(get(invitations)).toHaveLength(2));
	return invitations;
}

describe('writing invitations', () => {
	beforeEach(() => {
		vi.stubGlobal('localStorage', { token: 'token' });
		api.projectInvitations.mockReset().mockResolvedValue({ items: [invitation('a'), invitation('b')] });
		api.respondToInvitation.mockReset();
	});

	it('removes an answered invitation', async () => {
		const invitations = await store();
		api.respondToInvitation.mockResolvedValue({ project_id: 'p-a', status: 'accepted' });
		await expect(invitations.respond('a', 'accept')).resolves.toEqual({ project_id: 'p-a', status: 'accepted' });
		expect(api.respondToInvitation).toHaveBeenCalledWith('token', 'a', 'accept');
		expect(get(invitations).map((item) => item.id)).toEqual(['b']);
	});

	it('removes an invitation that is no longer available and reports it', async () => {
		const invitations = await store();
		const missing = Object.assign(new Error('Writing invitation not found'), { status: 404 });
		api.respondToInvitation.mockRejectedValue(missing);
		await expect(invitations.respond('a', 'reject')).rejects.toBe(missing);
		expect(get(invitations).map((item) => item.id)).toEqual(['b']);
	});

	it('keeps the invitation after another failure', async () => {
		const invitations = await store();
		api.respondToInvitation.mockRejectedValue(Object.assign(new Error('Request failed (500)'), { status: 500 }));
		await expect(invitations.respond('a', 'accept')).rejects.toThrow('Request failed (500)');
		expect(get(invitations).map((item) => item.id)).toEqual(['a', 'b']);
	});

	it('tells open views to re-check access when sharing changes', async () => {
		const invitations = await store();
		const handlers = new Map<string, (payload?: object) => void>();
		const socket = { on: (name: string, handler: () => void) => handlers.set(name, handler), off: vi.fn() };
		const listener = vi.fn();
		const stop = invitations.onAccessChange(listener);
		invitations.watchSocket(socket as never);
		handlers.get('writing-invitations')?.({});
		expect(listener).toHaveBeenCalledTimes(1);
		stop();
		handlers.get('writing-invitations')?.({});
		expect(listener).toHaveBeenCalledTimes(1);
	});

	it('reports an invitee decision to the inviter', async () => {
		const onDecision = vi.fn();
		const invitations = createWritingInvitations(vi.fn(), onDecision);
		invitations.setAccount('owner');
		const handlers = new Map<string, (payload?: object) => void>();
		const socket = { on: (name: string, handler: () => void) => handlers.set(name, handler), off: vi.fn() };
		const listener = vi.fn();
		invitations.onAccessChange(listener);
		invitations.watchSocket(socket as never);
		const decision = { project_id: 'p', project_title: 'Draft', name: 'Bob', status: 'accepted' };
		handlers.get('writing-invitations')?.({ invitation_id: 'a', decision });
		expect(listener).toHaveBeenCalledTimes(1);
		expect(onDecision).toHaveBeenCalledWith(decision);
	});
});
