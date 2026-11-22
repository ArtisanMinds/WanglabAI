import { WEBUI_API_BASE_URL } from '$lib/constants';

const getLang = () => {
	try {
		if (typeof localStorage === 'undefined') return null;
		return localStorage.getItem('locale');
	} catch {
		return null;
	}
};

const getLangHeader = (): Record<string, string> => {
	const lang = getLang();
	return lang ? { 'X-WebUI-Lang': lang } : {};
};

const parseJSON = async (res: Response) => {
	const text = await res.text().catch(() => '');

	let payload: any = null;
	if (text) {
		try {
			payload = JSON.parse(text);
		} catch {
			payload = { detail: text };
		}
	} else {
		payload = {};
	}

	if (!res.ok) throw payload;
	return payload;
};

export const claimMyLowBalanceNotice = async (token: string): Promise<boolean> =>
	fetch(`${WEBUI_API_BASE_URL}/subscriptions/me/low-balance-notice`, {
		method: 'POST', headers: { Authorization: `Bearer ${token}` }
	}).then(parseJSON);

export const getMySubscriptionStatus = async (token: string) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}/subscriptions/me`, {
		method: 'GET',
		headers: {
			Authorization: `Bearer ${token}`,
			...getLangHeader()
		}
	})
		.then(parseJSON)
		.catch((err) => {
			console.log(err);
			error = err?.detail ?? err;
			return null;
		});

	if (error) throw error;
	return res;
};

export const getUserSubscriptionStatus = async (token: string, userId: string) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}/subscriptions/${userId}`, {
		method: 'GET',
		headers: {
			Authorization: `Bearer ${token}`,
			...getLangHeader()
		}
	})
		.then(parseJSON)
		.catch((err) => {
			console.log(err);
			error = err?.detail ?? err;
			return null;
		});

	if (error) throw error;
	return res;
};

export const upsertSubscription = async (token: string, userId: string, data: object) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}/subscriptions/${userId}`, {
		method: 'POST',
		headers: {
			Authorization: `Bearer ${token}`,
			Accept: 'application/json',
			'Content-Type': 'application/json',
			...getLangHeader()
		},
		body: JSON.stringify(data)
	})
		.then(parseJSON)
		.catch((err) => {
			console.log(err);
			error = err?.detail ?? err;
			return null;
		});

	if (error) throw error;
	return res;
};

export const extendSubscription = async (token: string, userId: string, data: object) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}/subscriptions/${userId}/extend`, {
		method: 'POST',
		headers: {
			Authorization: `Bearer ${token}`,
			Accept: 'application/json',
			'Content-Type': 'application/json',
			...getLangHeader()
		},
		body: JSON.stringify(data)
	})
		.then(parseJSON)
		.catch((err) => {
			console.log(err);
			error = err?.detail ?? err;
			return null;
		});

	if (error) throw error;
	return res;
};

export const expireSubscription = async (token: string, userId: string) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}/subscriptions/${userId}/expire`, {
		method: 'POST',
		headers: {
			Authorization: `Bearer ${token}`,
			Accept: 'application/json',
			...getLangHeader()
		}
	})
		.then(parseJSON)
		.catch((err) => {
			console.log(err);
			error = err?.detail ?? err;
			return null;
		});

	if (error) throw error;
	return res;
};

export const resetSubscriptionBalance = async (token: string, userId: string) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}/subscriptions/${userId}/balance/reset`, {
		method: 'POST',
		headers: {
			Authorization: `Bearer ${token}`,
			Accept: 'application/json',
			...getLangHeader()
		}
	})
		.then(parseJSON)
		.catch((err) => {
			console.log(err);
			error = err?.detail ?? err;
			return null;
		});

	if (error) throw error;
	return res;
};

export const listMySubscriptionEvents = async (
	token: string,
	limit: number = 50,
	offset: number = 0
) => {
	let error = null;

	const res = await fetch(
		`${WEBUI_API_BASE_URL}/subscriptions/me/events?limit=${limit}&offset=${offset}`,
		{
			method: 'GET',
			headers: {
				Authorization: `Bearer ${token}`,
				...getLangHeader()
			}
		}
	)
		.then(parseJSON)
		.catch((err) => {
			console.log(err);
			error = err?.detail ?? err;
			return null;
		});

	if (error) throw error;
	return res;
};

export const listUserSubscriptionEvents = async (
	token: string,
	userId: string,
	limit: number = 50,
	offset: number = 0
) => {
	let error = null;

	const res = await fetch(
		`${WEBUI_API_BASE_URL}/subscriptions/${userId}/events?limit=${limit}&offset=${offset}`,
		{
			method: 'GET',
			headers: {
				Authorization: `Bearer ${token}`,
				...getLangHeader()
			}
		}
	)
		.then(parseJSON)
		.catch((err) => {
			console.log(err);
			error = err?.detail ?? err;
			return null;
		});

	if (error) throw error;
	return res;
};

export const listAllSubscriptionEvents = async (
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

	const res = await fetch(
		`${WEBUI_API_BASE_URL}/subscriptions/admin/events?${searchParams.toString()}`,
		{
			method: 'GET',
			headers: {
				Authorization: `Bearer ${token}`,
				...getLangHeader()
			}
		}
	)
		.then(parseJSON)
		.catch((err) => {
			console.log(err);
			error = err?.detail ?? err;
			return null;
		});

	if (error) throw error;
	return res;
};

export const getSubscriptionStats = async (token: string, data: object, signal?: AbortSignal) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}/subscriptions/admin/statistics`, {
		method: 'POST',
		signal,
		headers: {
			Authorization: `Bearer ${token}`,
			Accept: 'application/json',
			'Content-Type': 'application/json',
			...getLangHeader()
		},
		body: JSON.stringify(data)
	})
		.then(parseJSON)
		.catch((err) => {
			if (signal?.aborted) throw err;
			error = err?.detail ?? err;
			return null;
		});

	if (error) throw error;
	return res;
};

export const deleteSubscriptionEvents = async (token: string, timestamp: number) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}/subscriptions/admin/events`, {
		method: 'DELETE',
		headers: {
			Authorization: `Bearer ${token}`,
			Accept: 'application/json',
			'Content-Type': 'application/json',
			...getLangHeader()
		},
		body: JSON.stringify({ timestamp })
	})
		.then(parseJSON)
		.catch((err) => {
			console.log(err);
			error = err?.detail ?? err;
			return null;
		});

	if (error) throw error;
	return res;
};

const postJSON = async (path: string, token: string, data?: object) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}${path}`, {
		method: 'POST',
		headers: {
			Authorization: `Bearer ${token}`,
			Accept: 'application/json',
			'Content-Type': 'application/json',
			...getLangHeader()
		},
		body: data === undefined ? undefined : JSON.stringify(data)
	})
		.then(parseJSON)
		.catch((err) => {
			console.log(err);
			error = err?.detail ?? err;
			return null;
		});

	if (error) throw error;
	return res;
};

const getJSON = async (path: string, token: string, signal?: AbortSignal) => {
	let error = null;

	const res = await fetch(`${WEBUI_API_BASE_URL}${path}`, {
		method: 'GET',
		signal,
		headers: {
			Authorization: `Bearer ${token}`,
			...getLangHeader()
		}
	})
		.then(parseJSON)
		.catch((err) => {
			if (signal?.aborted) throw err;
			console.log(err);
			error = err?.detail ?? err;
			return null;
		});

	if (error) throw error;
	return res;
};

/** Spend one reset card: balance -> full current-period quota; the cycle is unchanged. */
export const spendMyResetCard = async (token: string) =>
	postJSON('/subscriptions/me/reset-card/use', token);

/** Add cards to one user; they expire with the user's current period. */
export const grantUserResetCards = async (
	token: string,
	userId: string,
	count: number,
	note?: string
) =>
	postJSON(`/subscriptions/${userId}/reset-cards`, token, {
		count,
		note: note || undefined
	});

/** Preview setting the end date (`YYYY-MM-DD`, 06:00 in the subscription timezone). */
export const previewSubscriptionEndDate = async (
	token: string,
	userId: string,
	endsOn: string,
	plan?: string,
	upgradeMode?: 'accumulate' | 'reset'
) =>
	postJSON(`/subscriptions/${userId}/end-date/preview`, token, {
		ends_on: endsOn,
		plan: plan || undefined,
		upgrade_mode: upgradeMode
	});

export const updateUserResetCardPolicy = async (
	token: string,
	userId: string,
	resetCardsPerPeriod: number
) =>
	postJSON(`/subscriptions/${userId}/reset-cards/policy`, token, {
		reset_cards_per_period: resetCardsPerPeriod
	});

/** 分组 = user.user_tags (exact value), not permission groups. */
export const previewUserTag = async (token: string, tag: string) =>
	postJSON('/subscriptions/admin/user-tags/preview', token, { tag });

export const grantResetCardsByUserTag = async (
	token: string,
	data: { tag: string; count: number; note?: string; expected_users?: number }
) => postJSON('/subscriptions/admin/user-tags/reset-cards', token, data);

export const setResetCardPolicyByUserTag = async (
	token: string,
	data: { tag: string; reset_cards_per_period: number; expected_users?: number }
) => postJSON('/subscriptions/admin/user-tags/reset-cards/policy', token, data);

export const getMySubscriptionUsage = async (token: string, basis: 'subscription' | 'calendar_month' = 'subscription', signal?: AbortSignal) =>
	getJSON(`/subscriptions/me/usage?basis=${basis}`, token, signal);

export const getUserSubscriptionUsage = async (token: string, userId: string) =>
	getJSON(`/subscriptions/${userId}/usage`, token);

export const setUserResetCards = async (token: string, userId: string, count: number) =>
	postJSON('/subscriptions/' + userId + '/reset-cards/set', token, { count });

export const applySubscriptionAdjustment = async (
	token: string,
	userId: string,
	data: {
		credit_delta?: number | string;
		permanent_reset_cards_delta?: number;
		period_reset_cards_delta?: number;
		expected_credit?: number | string;
		expected_permanent_reset_cards?: number;
		expected_period_reset_cards?: number;
		request_id: string;
		note?: string;
	}
) => postJSON(`/subscriptions/${userId}/adjustments`, token, data);
