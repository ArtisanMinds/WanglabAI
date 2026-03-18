import { WEBUI_API_BASE_URL } from '$lib/constants';

export const listCreditLog = async (token: string, page: number, limit?: number) => {
	let error = null;

	const params = new URLSearchParams({ page: String(page) });
	if (limit !== undefined) params.set('limit', String(limit));

	const res = await fetch(`${WEBUI_API_BASE_URL}/credit/logs?${params.toString()}`, {
		method: 'GET',
		headers: {
			Authorization: `Bearer ${token}`
		}
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.log(err);
			error = err.detail;
			return null;
		});

	if (error) {
		throw error;
	}

	return res;
};

export const listAllCreditLog = async (
	token: string,
	page: number,
	limit: number,
	query: string,
	action?: string,
	start_time?: number,
	end_time?: number
) => {
	let error = null;

	const searchParams = new URLSearchParams();
	searchParams.set('page', `${page}`);
	searchParams.set('limit', `${limit}`);
	if (query) searchParams.set('query', query);
	if (action) searchParams.set('action', action);
	if (typeof start_time === 'number') searchParams.set('start_time', `${start_time}`);
	if (typeof end_time === 'number') searchParams.set('end_time', `${end_time}`);

	const res = await fetch(`${WEBUI_API_BASE_URL}/credit/all_logs?${searchParams.toString()}`, {
		method: 'GET',
		headers: {
			Authorization: `Bearer ${token}`
		}
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.log(err);
			error = err.detail;
			return null;
		});

	if (error) {
		throw error;
	}

	return res;
};

export const getCreditStats = async (token: string, data: object) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}/credit/statistics`, {
		method: 'POST',
		headers: {
			Authorization: `Bearer ${token}`,
			Accept: 'application/json',
			'Content-Type': 'application/json'
		},
		body: JSON.stringify(data)
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.log(err);
			error = err.detail;
			return null;
		});

	if (error) {
		throw error;
	}

	return res;
};

export const deleteCreditLogs = async (token: string, timestamp: number) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}/credit/logs`, {
		method: 'DELETE',
		headers: {
			Authorization: `Bearer ${token}`,
			Accept: 'application/json',
			'Content-Type': 'application/json'
		},
		body: JSON.stringify({ timestamp })
	})
		.then(async (res) => {
			if (!res.ok) throw await res.json();
			return res.json();
		})
		.catch((err) => {
			console.log(err);
			error = err.detail;
			return null;
		});

	if (error) {
		throw error;
	}

	return res;
};
