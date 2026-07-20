import { RETRIEVAL_API_BASE_URL } from '$lib/constants';

const parseResponse = async (res: Response) => {
	const body = await res.json();
	if (!res.ok) throw body?.detail ?? body;
	return body;
};

export const getRAGConfig = async (token: string) => {
	return await fetch(`${RETRIEVAL_API_BASE_URL}/config`, {
		headers: { authorization: `Bearer ${token}` }
	}).then(parseResponse);
};

export const updateRAGConfig = async (token: string, payload: Record<string, unknown>) => {
	return await fetch(`${RETRIEVAL_API_BASE_URL}/config/update`, {
		method: 'POST',
		headers: {
			'Content-Type': 'application/json',
			authorization: `Bearer ${token}`
		},
		body: JSON.stringify(payload)
	}).then(parseResponse);
};
