import { WEBUI_API_BASE_URL } from '$lib/constants';

export type TerminalPermission = 'read-only' | 'workspace-write' | 'danger-full-access';

export type AgentModes = {
	items: { id: string; name: string }[];
	default: string;
	default_permission: TerminalPermission;
};

export async function getAgentModes(token: string, signal?: AbortSignal): Promise<AgentModes> {
	const response = await fetch(`${WEBUI_API_BASE_URL}/wanglab/dsh/modes`, {
		headers: { Authorization: `Bearer ${token}` },
		signal
	});
	if (!response.ok) throw new Error('Failed to load modes');
	return response.json();
}

export async function setDefaultAgentMode(token: string, mode: string): Promise<string> {
	const response = await fetch(`${WEBUI_API_BASE_URL}/wanglab/dsh/modes/default`, {
		method: 'PUT',
		headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
		body: JSON.stringify({ mode })
	});
	if (!response.ok) throw new Error('Failed to save default mode');
	return (await response.json()).default;
}

export async function setDefaultTerminalPermission(token: string, preset: TerminalPermission): Promise<TerminalPermission> {
	const response = await fetch(`${WEBUI_API_BASE_URL}/wanglab/dsh/modes/default-permission`, {
		method: 'PUT',
		headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
		body: JSON.stringify({ preset })
	});
	if (!response.ok) throw new Error('Failed to save default terminal permissions');
	return (await response.json()).default_permission;
}
