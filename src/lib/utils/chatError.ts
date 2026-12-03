/** Return a readable message for provider and HTTP errors shown in chat. */
export const readChatErrorMessage = (error: unknown, fallback: string): string => {
	const text = (value: unknown): string | null => {
		if (typeof value === 'string') {
			const trimmed = value.trim();
			return trimmed || null;
		}
		if (value instanceof Error) {
			const trimmed = value.message.trim();
			return trimmed || null;
		}
		return null;
	};

	const direct = text(error);
	if (direct) return direct;
	if (!error || typeof error !== 'object') return fallback;

	const record = error as Record<string, unknown>;
	for (const key of ['detail', 'error_message', 'message']) {
		const value = text(record[key]);
		if (value) return value;
	}

	for (const nested of [record.detail, record.error]) {
		const nestedText = text(nested);
		if (nestedText) return nestedText;
		if (nested && typeof nested === 'object') {
			for (const key of ['detail', 'message']) {
				const value = text((nested as Record<string, unknown>)[key]);
				if (value) return value;
			}
		}
	}

	try {
		const serialized = JSON.stringify(error);
		if (serialized && serialized !== '{}') return serialized;
	} catch {
		// Circular provider errors still get the stable user-facing fallback.
	}
	return fallback;
};

export type UserChatErrorKey =
	| 'Insufficient balance. Contact the administrator or use a reset card in Settings → Subscription.'
	| 'This group request cannot start. Contact the group PI.'
	| 'Your subscription has ended. Contact the administrator to renew it.'
	| 'Model service quota is insufficient. Please contact the administrator.'
	| 'Model credentials are not configured. Please contact the administrator.'
	| 'Model authentication failed. Please contact the administrator.'
	| 'The request rate is limited. Please try again shortly.'
	| 'The conversation exceeds the model context limit. Reduce the context and retry.'
	| 'The model response timed out. Please try again shortly.'
	| 'The model service is temporarily unavailable. Please try again shortly.'
	| 'The request could not be completed. Please try again or contact the administrator.';

/** Convert provider/transport failures to stable user copy without exposing diagnostics. */
export const userChatErrorKey = (error: unknown): UserChatErrorKey => {
	const detail = readChatErrorMessage(error, '').toLowerCase();
	const record = error && typeof error === 'object' ? (error as Record<string, unknown>) : {};
	const nested = record.error && typeof record.error === 'object'
		? (record.error as Record<string, unknown>)
		: {};
	const code = [record.code, record.type, nested.code, nested.type]
		.filter((value): value is string => typeof value === 'string')
		.join(' ')
		.toLowerCase();
	const signal = `${code} ${detail}`;

	if (detail.includes('group request cannot start') || detail.includes('课题组任务暂时无法开始')) return 'This group request cannot start. Contact the group PI.';
	if (detail.includes('subscription has ended') || detail.includes('订阅已到期')) return 'Your subscription has ended. Contact the administrator to renew it.';
	if (/insufficient[_-]quota|account[_-]quota/.test(signal) || /模型(?:服务|账号).*额度不足|model service quota/.test(detail)) return 'Model service quota is insufficient. Please contact the administrator.';
	if (/insufficient[_\s-]*balance|余额不足|额度不足|balance.{0,24}(?:low|insufficient|exhausted)|not enough credits?/.test(signal)) {
		return 'Insufficient balance. Contact the administrator or use a reset card in Settings → Subscription.';
	}
	if (/missing[_\s-]*credential|no credential|credential.{0,24}(?:not set|missing)|apikeyenv|credential.*not configured/.test(signal)) {
		return 'Model credentials are not configured. Please contact the administrator.';
	}
	if (/insufficient[_\s-]*quota|account[_\s-]*quota|\bquota\b|\b402\b/.test(signal)) {
		return 'Model service quota is insufficient. Please contact the administrator.';
	}
	if (/invalid[_\s-]*api[_\s-]*key|authentication[_\s-]*error|unauthorized|\b401\b|\b403\b/.test(signal)) {
		return 'Model authentication failed. Please contact the administrator.';
	}
	if (/rate[_\s-]*limit|\b429\b|too many requests/.test(signal)) {
		return 'The request rate is limited. Please try again shortly.';
	}
	if (/context.{0,32}(?:window|length|limit)|too many tokens|prompt.{0,24}too (?:large|long)/.test(signal)) {
		return 'The conversation exceeds the model context limit. Reduce the context and retry.';
	}
	if (/timeout|timed out|deadline exceeded/.test(signal)) {
		return 'The model response timed out. Please try again shortly.';
	}
	if (/upstream|temporarily unavailable|connection (?:reset|refused)|network|\b5\d\d\b|server error/.test(signal)) {
		return 'The model service is temporarily unavailable. Please try again shortly.';
	}
	return 'The request could not be completed. Please try again or contact the administrator.';
};
