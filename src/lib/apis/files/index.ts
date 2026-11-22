import { WEBUI_API_BASE_URL } from '$lib/constants';
import fileSaver from 'file-saver';

export async function saveDownload(response: Response | Blob, name: string) {
	if (response instanceof Response && !response.ok) throw new Error('Download failed');
	fileSaver.saveAs(response instanceof Response ? await response.blob() : response, name);
}

/** Resolve an immutable sent-file reference to the current user's retained upload. */
export const resolveDshFileAttachment = async (token: string, attachment: unknown) => {
	const response = await fetch(`${WEBUI_API_BASE_URL}/wanglab/dsh/attachments/resolve`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
		body: JSON.stringify(attachment)
	});
	if (!response.ok) throw new Error('Attachment unavailable');
	const value: unknown = await response.json();
	if (!value || typeof value !== 'object' || !('id' in value) || typeof value.id !== 'string'
		|| !/^[a-zA-Z0-9_-]+$/.test(value.id)) throw new Error('Invalid attachment');
	return value.id;
};

export type UploadProgress = { loaded: number; total: number; percent: number };
export type UploadOptions = {
	onUploadProgress?: (progress: UploadProgress) => void;
	signal?: AbortSignal;
};

export const uploadFormData = <T>(
	url: string,
	token: string,
	data: FormData,
	options: UploadOptions = {}
): Promise<T> =>
	new Promise((resolve, reject) => {
		if (options.signal?.aborted) {
			reject(new DOMException('Upload cancelled', 'AbortError'));
			return;
		}
		const xhr = new XMLHttpRequest();
		const abort = () => xhr.abort();
		xhr.open('POST', url);
		xhr.setRequestHeader('Accept', 'application/json');
		xhr.setRequestHeader('Authorization', `Bearer ${token}`);
		xhr.upload.onprogress = (event) => {
			if (event.lengthComputable)
				options.onUploadProgress?.({
					loaded: event.loaded,
					total: event.total,
					percent: (event.loaded / event.total) * 100
				});
		};
		xhr.onload = () => {
			let body;
			try {
				body = xhr.responseText ? JSON.parse(xhr.responseText) : null;
			} catch {
				reject(new Error(xhr.statusText || 'Invalid upload response'));
				return;
			}
			if (xhr.status < 200 || xhr.status >= 300) {
				reject(new Error(body?.detail || body?.message || xhr.statusText || 'Upload failed'));
				return;
			}
			const file = data.get('file');
			const size = file instanceof Blob ? file.size : 0;
			options.onUploadProgress?.({ loaded: size, total: size, percent: 100 });
			resolve(body);
		};
		xhr.onerror = () => reject(new Error(xhr.statusText || 'Upload failed'));
		xhr.onabort = () => reject(new DOMException('Upload cancelled', 'AbortError'));
		xhr.onloadend = () => options.signal?.removeEventListener('abort', abort);
		options.signal?.addEventListener('abort', abort, { once: true });
		xhr.send(data);
	});

export const uploadFile = async (
	token: string,
	file: File,
	metadata?: object | null,
	process?: boolean | null,
	callbacks?: UploadOptions & {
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

	return uploadFormData<any>(
		`${WEBUI_API_BASE_URL}/files/?${searchParams.toString()}`,
		token,
		data,
		callbacks
	);
};

export const getFileById = async (token: string, id: string, signal?: AbortSignal) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}/files/${id}`, {
		method: 'GET',
		signal,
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
			if (signal?.aborted) throw err;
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
	const response = await fetch(`${WEBUI_API_BASE_URL}/files/${id}`, {
		method: 'DELETE',
		headers: {
			Accept: 'application/json',
			authorization: `Bearer ${token}`
		}
	});
	const body = await response.json();
	if (!response.ok) {
		throw new Error(body.detail || response.statusText);
	}
	return body;
};
