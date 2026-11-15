import { WEBUI_API_BASE_URL } from '$lib/constants';

export type TerminalPermission = 'read-only' | 'workspace-write' | 'danger-full-access';
export type BuiltinAgentMode = 'minimal' | 'standard';
/** `fetch` is the saved key of the combined Search switch (web search and page reading). */
export type OptionalModeCapability = 'fetch' | 'image' | 'professional_search' | 'subagents' | 'workflow' | 'goal';
export type ModeCapabilityDefaults = {
	minimal: { fetch: boolean; image: boolean };
	standard: { image: boolean; subagents: boolean; workflow: boolean; goal: boolean };
};

export type AgentModes = {
	items: { id: string; name: string }[];
	default: string;
	default_permission: TerminalPermission;
	capability_defaults: ModeCapabilityDefaults;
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

export async function setDefaultModeCapability(
	token: string,
	mode: BuiltinAgentMode,
	capability: OptionalModeCapability,
	enabled: boolean,
	signal?: AbortSignal
): Promise<ModeCapabilityDefaults> {
	const response = await fetch(`${WEBUI_API_BASE_URL}/wanglab/dsh/modes/capabilities`, {
		method: 'PUT',
		headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
		body: JSON.stringify({ mode, capability, enabled }),
		signal
	});
	if (!response.ok) throw new Error('Failed to save capability defaults');
	return (await response.json()).capability_defaults;
}
