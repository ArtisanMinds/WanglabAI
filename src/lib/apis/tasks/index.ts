import { WEBUI_API_BASE_URL } from '$lib/constants';

export type TaskConfig = {
	TITLE_GENERATION_MODEL: string;
	ENABLE_TITLE_GENERATION: boolean;
	TITLE_GENERATION_PROMPT_TEMPLATE: string;
};

export const getTaskConfig = async (token: string): Promise<TaskConfig> => {
	const res = await fetch(`${WEBUI_API_BASE_URL}/tasks/config`, {
		headers: { Authorization: `Bearer ${token}` }
	});
	if (!res.ok) throw await res.json();
	return res.json();
};

export const updateTaskConfig = async (token: string, config: TaskConfig): Promise<TaskConfig> => {
	const res = await fetch(`${WEBUI_API_BASE_URL}/tasks/config/update`, {
		method: 'POST',
		headers: {
			'Content-Type': 'application/json',
			Authorization: `Bearer ${token}`
		},
		body: JSON.stringify(config)
	});
	if (!res.ok) throw await res.json();
	return res.json();
};

export const checkActiveChats = async (token: string, chatIds: string[]) => {
	const res = await fetch(`${WEBUI_API_BASE_URL}/tasks/active/chats`, {
		method: 'POST',
		headers: {
			'Content-Type': 'application/json',
			Authorization: `Bearer ${token}`
		},
		body: JSON.stringify({ chat_ids: chatIds })
	});
	if (!res.ok) throw await res.json();
	return res.json();
};
