import { WEBUI_API_BASE_URL } from '$lib/constants';

export const uploadFile = async (
	token: string,
	file: File,
	metadata?: object | null,
	process?: boolean | null,
	callbacks?: {
		onUploadProgress?: (progress: { loaded: number; total: number; percent: number }) => void;
		onProcessProgress?: (progress: Record<string, unknown>) => void;
	}
) => {
	const data = new FormData();
	data.append('file', file);
	if (metadata) {
		data.append('metadata', JSON.stringify(metadata));
	}

	const searchParams = new URLSearchParams();
	if (process !== undefined && process !== null) {
		searchParams.append('process', String(process));
	}

	let error = null;

	const res: any = await new Promise<any>((resolve) => {
		const xhr = new XMLHttpRequest();
		xhr.open('POST', `${WEBUI_API_BASE_URL}/files/?${searchParams.toString()}`);
		xhr.setRequestHeader('Accept', 'application/json');
		xhr.setRequestHeader('authorization', `Bearer ${token}`);

		xhr.upload.onprogress = (event) => {
			if (!event.lengthComputable) {
				return;
			}

			callbacks?.onUploadProgress?.({
				loaded: event.loaded,
				total: event.total,
				percent: Math.min(100, Math.max(0, (event.loaded / event.total) * 100))
			});
		};

		xhr.onload = () => {
			let json = null;
			try {
				json = xhr.responseText ? JSON.parse(xhr.responseText) : null;
			} catch (err) {
				error = err instanceof Error ? err.message : `${err}`;
				resolve(null);
				return;
			}

			if (xhr.status < 200 || xhr.status >= 300) {
				error = json?.detail || json?.message || xhr.statusText;
				console.error(json);
				resolve(null);
				return;
			}

			callbacks?.onUploadProgress?.({
				loaded: file.size,
				total: file.size,
				percent: 100
			});
			resolve(json);
		};

		xhr.onerror = () => {
			error = xhr.statusText || 'Upload failed';
			resolve(null);
		};

		xhr.send(data);
	}).catch((err) => {
		error = err?.detail || err?.message || `${err}`;
		console.error(err);
		return null;
	});

	if (error) {
		throw error;
	}

	if (error) {
		throw error;
	}

	return res;
};

export const getFileById = async (token: string, id: string) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}/files/${id}`, {
		method: 'GET',
		headers: {
			Accept: 'application/json',
			'Content-Type': 'application/json',
			authorization: `Bearer ${token}`
		}
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.then((json) => {
			return json;
		})
		.catch((err) => {
			error = err.detail;
			console.error(err);
			return null;
		});

	if (error) {
		throw error;
	}

	return res;
};

export const getFileContentById = async (id: string) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}/files/${id}/content`, {
		method: 'GET',
		headers: {
			Accept: 'application/json'
		},
		credentials: 'include'
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return await res.arrayBuffer();
		})
		.catch((err) => {
			error = err.detail;
			console.error(err);

			return null;
		});

	if (error) {
		throw error;
	}

	return res;
};

export const deleteFileById = async (token: string, id: string) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}/files/${id}`, {
		method: 'DELETE',
		headers: {
			Accept: 'application/json',
			'Content-Type': 'application/json',
			authorization: `Bearer ${token}`
		}
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.then((json) => {
			return json;
		})
		.catch((err) => {
			error = err.detail;
			console.error(err);
			return null;
		});

	if (error) {
		throw error;
	}

	return res;
};
