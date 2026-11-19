export const formatCredit = (value: unknown, decimals: number = 6): string => {
	if (value === null || value === undefined) return '0';
	const raw = typeof value === 'string' ? value : String(value);
	const num = Number(raw);
	if (!Number.isFinite(num)) return raw;
	if (raw.toLowerCase().includes('e')) {
		return num.toFixed(Math.min(12, Math.max(2, decimals))).replace(/\.?0+$/, '');
	}
	return num.toFixed(decimals).replace(/\.?0+$/, '');
};

export function formatCreditEstimate(value: number, high = value) {
	const format = (n: number) => n > 0 && n < 0.005 ? '<0.01' : n.toFixed(2);
	const lowLabel = format(value), highLabel = format(high);
	return lowLabel === highLabel ? lowLabel : `${lowLabel}–${highLabel}`;
}

export const creditAdjustmentValues = (
	before: string,
	amount: string,
	mode: 'increase' | 'set'
): { before: string; after: string; delta: string } | null => {
	const parse = (value: string) => {
		const match = /^([+-]?)(\d*)(?:\.(\d*))?(?:e([+-]?\d+))?$/i.exec(value.trim());
		if (!match || !(match[2] || match[3])) return null;
		const exponent = Number(match[4] || 0);
		const fraction = match[3] || '';
		if (Math.abs(exponent) > 24 || match[2].length + fraction.length > 48) return null;
		const scale = fraction.length - exponent;
		const coefficient = BigInt((match[1] === '-' ? '-' : '') + (match[2] || '0') + fraction);
		return {
			coefficient: coefficient * 10n ** BigInt(Math.max(0, -scale)),
			scale: Math.max(0, scale)
		};
	};
	const balance = parse(before);
	const input = parse(amount);
	if (!balance || !input || input.coefficient < 0n) return null;
	const scale = Math.max(balance.scale, input.scale);
	const oldValue = balance.coefficient * 10n ** BigInt(scale - balance.scale);
	const inputValue = input.coefficient * 10n ** BigInt(scale - input.scale);
	const newValue = mode === 'set' ? inputValue : oldValue + inputValue;
	const delta = newValue - oldValue;
	if (
		(newValue < 0n ? -newValue : newValue) >= 1000000000000n * 10n ** BigInt(scale) ||
		delta === 0n ||
		(delta < 0n ? -delta : delta) > 1000000n * 10n ** BigInt(scale)
	)
		return null;
	const format = (value: bigint) => {
		const digits = (value < 0n ? -value : value).toString().padStart(scale + 1, '0');
		const decimal = scale
			? `${digits.slice(0, -scale)}.${digits.slice(-scale)}`.replace(/\.?0+$/, '')
			: digits;
		return (value < 0n ? '-' : '') + decimal;
	};
	return { before, after: format(newValue), delta: format(delta) };
};

export const formatTimeOfDay = (seconds: number): string => {
	const s = Math.max(0, Math.floor(Number(seconds || 0)));
	const hh = String(Math.floor(s / 3600) % 24).padStart(2, '0');
	const mm = String(Math.floor((s % 3600) / 60)).padStart(2, '0');
	return `${hh}:${mm}`;
};

export const formatRemaining = (seconds: number, t: (key: string) => string): string => {
	const s = Math.max(0, Math.floor(seconds || 0));
	const days = Math.floor(s / 86400);
	const hours = Math.floor((s % 86400) / 3600);
	const minutes = Math.floor((s % 3600) / 60);
	if (days > 0) return `${days} ${t('Days')} ${hours} ${t('Hours')}`;
	if (hours > 0) return `${hours} ${t('Hours')} ${minutes} ${t('Minutes')}`;
	return `${minutes} ${t('Minutes')}`;
};

export const planLabel = (plan: string, t: (key: string, params?: any) => string): string => {
	const p = (plan || '').toLowerCase();
	if (p === 'trial') return t('Trial');
	if (p) return t('Subscription');
	return '-';
};

export const resetModeLabel = (mode: string, t: (key: string) => string): string => {
	if ((mode || '').toLowerCase() === 'top_up_to') return t('Top up to');
	return t('Reset to');
};

export const subscriptionStatusLabel = (status: string, t: (key: string) => string): string => {
	switch (status) {
		case 'active':
			return t('Subscription Active');
		case 'pending':
			return t('Subscription Pending');
		case 'expired':
			return t('Subscription Expired');
		default:
			return t('Subscription None');
	}
};

export const subscriptionStatusColor = (status: string): string => {
	switch (status) {
		case 'active':
			return 'text-green-600';
		case 'pending':
			return 'text-yellow-600';
		case 'expired':
			return 'text-gray-500 dark:text-gray-400';
		default:
			return 'text-gray-400 dark:text-gray-500';
	}
};

export const balanceResetScheduleLabel = (
	balanceReset: any,
	t: (key: string, params?: any) => string
): string => {
	if (!balanceReset) return '';
	const kind = String(balanceReset.kind || '');
	if (kind === 'months' && balanceReset.interval_months) {
		if (Number(balanceReset.interval_months) === 1) return t('Every month');
		return t('Every {{count}} months', { count: balanceReset.interval_months });
	}
	if (kind === 'daily_time' && balanceReset.time_of_day_seconds !== undefined) {
		return t('Daily at {{time}}', { time: formatTimeOfDay(balanceReset.time_of_day_seconds) });
	}
	if (kind === 'days' && balanceReset.interval_days) {
		if (Number(balanceReset.interval_days) === 1) return t('Every day');
		return t('Every {{count}} days', { count: balanceReset.interval_days });
	}
	return '';
};

export const subscriptionEventLabel = (action: string, t: (key: string) => string): string => {
	switch ((action || '').toLowerCase()) {
		case 'created':
			return t('Subscription created');
		case 'renewed':
			return t('Subscription renewed');
		case 'updated':
			return t('Subscription updated');
		case 'extended':
			return t('Subscription extended');
		case 'expired_admin':
			return t('Subscription expired');
		case 'balance_reset_manual':
			return t('Reset Credit');
		case 'balance_adjusted':
			return t('Balance adjusted');
		case 'reset_cards_set':
			return t('Reset card balance updated');
		case 'reset_cards_granted':
			return t('Reset cards granted');
		case 'end_date_set':
			return t('End date set');
		case 'reset_cards_policy_updated':
			return t('Reset cards per period updated');
		case 'reset_card_used':
			return t('Reset card used');
		default:
			return action || '-';
	}
};

export const isZhLang = (lang: string | null | undefined): boolean => {
	return String(lang || '')
		.toLowerCase()
		.startsWith('zh');
};

export const subscriptionEventDetails = (
	event: { old?: Record<string, unknown> | null; new?: Record<string, unknown> | null },
	t: (key: string) => string
): string[] => {
	const before = event.old ?? {};
	const after = event.new ?? {};
	const details: string[] = [];
	const fields = [
		['credit', 'Credit'],
		['period_reset_cards', 'Period reset cards'],
		['permanent_reset_cards', 'Subscription reset cards'],
		['reset_cards_per_period', 'Reset cards per period']
	];
	if (!('period_reset_cards' in after) && !('permanent_reset_cards' in after)) {
		fields.push(['reset_cards', 'Reset Cards']);
	}
	for (const [key, label] of fields) {
		const previous = before[key] ?? after[`${key}_before`];
		const next = after[key];
		if (previous == null || next == null || previous === '' || next === '') continue;
		if (!Number.isFinite(Number(previous)) || !Number.isFinite(Number(next))) continue;
		if (Number(previous) === Number(next)) continue;
		details.push(`${t(label)} ${formatCredit(previous)} → ${formatCredit(next)}`);
	}
	return details;
};

export const formatSubscriptionSummaryLine = (
	endsAtEpochSeconds: number | null | undefined,
	nowEpochSeconds: number,
	lang: string | null | undefined
): string => {
	const endsAt = Number(endsAtEpochSeconds ?? 0);
	const now = Number(nowEpochSeconds ?? 0);
	if (!Number.isFinite(endsAt) || endsAt <= 0)
		return isZhLang(lang) ? '暂无订阅' : 'No subscription';
	if (!Number.isFinite(now) || now <= 0) return isZhLang(lang) ? '暂无订阅' : 'No subscription';

	const diff = endsAt - now;
	const days = Math.max(1, Math.ceil(Math.abs(diff) / 86400));
	if (diff > 0) return isZhLang(lang) ? `订阅剩余${days}天` : `Subscription ${days}d left`;
	return isZhLang(lang) ? `订阅过期${days}天` : `Subscription expired ${days}d`;
};

export const formatSubscriptionDateTime = (
	epochSeconds: number | null | undefined,
	lang: string | null | undefined,
	timezone: string | null | undefined = 'Asia/Shanghai'
): string => {
	const ts = Number(epochSeconds ?? 0);
	if (!Number.isFinite(ts) || ts <= 0) return '-';
	return new Date(ts * 1000).toLocaleString(lang || undefined, {
		timeZone: timezone || 'Asia/Shanghai',
		hour12: false
	});
};

export const formatSubscriptionDate = (
	epochSeconds: number | null | undefined,
	lang: string | null | undefined,
	timezone: string | null | undefined = 'Asia/Shanghai'
): string => {
	const ts = Number(epochSeconds ?? 0);
	if (!Number.isFinite(ts) || ts <= 0) return '-';
	return new Date(ts * 1000).toLocaleDateString(lang || undefined, {
		timeZone: timezone || 'Asia/Shanghai'
	});
};

export const formatSubscriptionRemainingTime = (
	remainingSeconds: number | null | undefined,
	lang: string | null | undefined
): string => {
	const seconds = Number(remainingSeconds ?? 0);
	if (!Number.isFinite(seconds) || seconds <= 0) {
		return isZhLang(lang) ? '0天 0小时' : '0d 0h';
	}

	let days = Math.floor(seconds / 86400);
	let hours = Math.ceil((seconds % 86400) / 3600);
	if (hours >= 24) {
		days += 1;
		hours = 0;
	}

	if (isZhLang(lang)) {
		return `${days}天 ${hours}小时`;
	}

	return `${days}d ${hours}h`;
};

export const getSubscriptionRemainingTone = (
	remainingSeconds: number | null | undefined
): 'normal' | 'warning' | 'danger' => {
	const seconds = Number(remainingSeconds ?? 0);
	if (!Number.isFinite(seconds) || seconds <= 0) return 'danger';
	if (seconds < 3 * 86400) return 'danger';
	if (seconds < 7 * 86400) return 'warning';
	return 'normal';
};

export const getSubscriptionRemainingClass = (
	remainingSeconds: number | null | undefined
): string => {
	const tone = getSubscriptionRemainingTone(remainingSeconds);
	if (tone === 'danger') return 'text-red-600 dark:text-red-400';
	if (tone === 'warning') return 'text-amber-600 dark:text-amber-400';
	return 'text-gray-700 dark:text-gray-300';
};

export const getSubscriptionNextUpdateAt = (statusObj: any): number | null => {
	if (!statusObj) return null;

	const now = Number(statusObj?.now ?? Math.floor(Date.now() / 1000));
	const endsAt = Number(statusObj?.subscription?.ends_at ?? statusObj?.ends_at ?? 0);
	if (Number.isFinite(endsAt) && endsAt > 0 && Number.isFinite(now) && endsAt <= now) {
		return null;
	}

	const nextResetAt = Number(statusObj?.balance_reset?.next_reset_at ?? 0);
	if (Number.isFinite(nextResetAt) && nextResetAt > 0) {
		return nextResetAt;
	}

	if (Number.isFinite(endsAt) && endsAt > 0) {
		return endsAt;
	}

	return null;
};

export const formatSubscriptionUpdateInterval = (
	targetEpochSeconds: number | null | undefined,
	nowEpochSeconds: number | null | undefined,
	lang: string | null | undefined
): string => {
	const target = Number(targetEpochSeconds ?? 0);
	const now = Number(nowEpochSeconds ?? 0);
	if (!Number.isFinite(target) || target <= 0 || !Number.isFinite(now) || target <= now) {
		return '-';
	}

	const diff = target - now;
	const days = Math.floor(diff / 86400);
	const hours = Math.floor((diff % 86400) / 3600);
	const minutes = Math.max(1, Math.ceil((diff % 3600) / 60));

	if (isZhLang(lang)) {
		if (days > 0) return hours > 0 ? `${days}天${hours}小时` : `${days}天`;
		if (hours > 0) return `${hours}小时${minutes}分钟`;
		return `${minutes}分钟`;
	}

	if (days > 0) return hours > 0 ? `${days}d ${hours}h` : `${days}d`;
	if (hours > 0) return `${hours}h ${minutes}m`;
	return `${minutes}m`;
};

export const subscriptionEventLabelShort = (
	action: string,
	lang: string | null | undefined
): string => {
	const key = String(action || '').toLowerCase();
	if (isZhLang(lang)) {
		switch (key) {
			case 'created':
				return '创建';
			case 'renewed':
				return '续订';
			case 'updated':
				return '更新';
			case 'extended':
				return '延长';
			case 'expired_admin':
				return '到期';
			case 'balance_reset_manual':
				return '重置积分';
			case 'balance_adjusted':
				return '调整余额';
			case 'reset_cards_set':
				return '修改重置卡';
			case 'reset_cards_granted':
				return '增加重置卡';
			case 'end_date_set':
				return '设定到期日';
			case 'reset_cards_policy_updated':
				return '每期重置卡';
			case 'reset_card_used':
				return '使用重置卡';
			default:
				return action || '-';
		}
	}

	switch (key) {
		case 'created':
			return 'Created';
		case 'renewed':
			return 'Renewed';
		case 'updated':
			return 'Updated';
		case 'extended':
			return 'Extended';
		case 'expired_admin':
			return 'Expired';
		case 'balance_reset_manual':
			return 'Credit reset';
		case 'balance_adjusted':
			return 'Balance adjusted';
		case 'reset_cards_set':
			return 'Cards updated';
		case 'reset_cards_granted':
			return 'Cards added';
		case 'end_date_set':
			return 'End date set';
		case 'reset_cards_policy_updated':
			return 'Cards per period';
		case 'reset_card_used':
			return 'Card used';
		default:
			return action || '-';
	}
};

export type ResetCardBlock = 'inactive' | 'no_card' | 'full' | null;

/** Why a reset card cannot be used now (mirrors the server checks), or null. */
export const resetCardBlockReason = (statusObj: any, credit: unknown): ResetCardBlock => {
	if (statusObj?.status !== 'active') return 'inactive';
	const quota = Number(statusObj?.balance_reset?.reset_credit ?? 0);
	if (!Number.isFinite(quota) || quota <= 0) return 'inactive';
	if (!(Number(statusObj?.reset_cards ?? 0) > 0)) return 'no_card';
	const balance = Number(credit ?? 0);
	if (Number.isFinite(balance) && balance >= quota) return 'full';
	return null;
};

export type UsageMetric = 'cost' | 'tokens' | 'requests';

export type UsageModelSlice = {
	name: string;
	value: number;
	cost: number;
	requests: number;
	tokens: number;
	input_tokens: number;
	output_tokens: number;
	cache_hit_rate: number | null;
};

/** The server ranks and folds each metric independently before sending it. */
export const usageModelSlices = (
	byModel: Array<any> | null | undefined,
	otherLabel: string,
	metric: UsageMetric = 'cost'
): UsageModelSlice[] =>
	(byModel ?? [])
		.filter((item) => Number.isFinite(Number(item?.[metric])) && Number(item?.[metric]) > 0)
		.map((item) => ({
			name: item?.other ? otherLabel : String(item?.name || item?.id || '-'),
			value: Number(item[metric]),
			cost: Number(item?.cost ?? 0),
			requests: Number(item?.requests ?? 0),
			tokens: Number(item?.tokens ?? 0),
			input_tokens: Number(item?.input_tokens ?? 0),
			output_tokens: Number(item?.output_tokens ?? 0),
			cache_hit_rate: item?.cache_hit_rate ?? null
		}))
		.sort((a, b) => b.value - a.value);

/** Only report the three requested categories when cache buckets are complete. */
export const usageTokenParts = (
	usage: any,
	labels: Record<string, string>
): Array<{ key: string; name: string; value: number; share: number }> => {
	if (usage?.token_breakdown_available !== true) return [];
	const parts = ['uncached_input_tokens', 'cache_read_tokens', 'output_tokens'].map((key) => ({
		key,
		name: labels[key] ?? key,
		value: Math.max(0, Number(usage?.[key] ?? 0))
	}));
	if (parts.some((part) => !Number.isFinite(part.value))) return [];
	const total = parts.reduce((sum, part) => sum + part.value, 0);
	return total > 0 ? parts.map((part) => ({ ...part, share: part.value / total })) : [];
};

/** Daily trend axes: short local date labels (MM-DD) and costs. */
export const usageDailySeries = (
	byDay: Array<any> | null | undefined
): { labels: string[]; costs: number[]; requests: number[]; tokens: number[] } => {
	const days = byDay ?? [];
	return {
		labels: days.map((day) => String(day?.date ?? '').slice(5)),
		costs: days.map((day) => Number(day?.cost ?? 0)),
		requests: days.map((day) => Number(day?.requests ?? 0)),
		tokens: days.map((day) => Number(day?.tokens ?? 0))
	};
};

/** The "永久" end date of the admin "set end date" option (YYYY-MM-DD). */
export const PERMANENT_END_DATE = '2099-12-31';

/** `YYYY-MM-DD HH:mm` in the subscription timezone (Asia/Shanghai by default). */
export const formatResetTime = (
	epochSeconds: number | null | undefined,
	timezone: string | null | undefined = 'Asia/Shanghai'
): string => {
	const ts = Number(epochSeconds ?? 0);
	if (!Number.isFinite(ts) || ts <= 0) return '-';
	const parts = Object.fromEntries(
		new Intl.DateTimeFormat('en-CA', {
			timeZone: timezone || 'Asia/Shanghai',
			year: 'numeric',
			month: '2-digit',
			day: '2-digit',
			hour: '2-digit',
			minute: '2-digit',
			hourCycle: 'h23'
		})
			.formatToParts(new Date(ts * 1000))
			.map((part) => [part.type, part.value])
	);
	return `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}`;
};

/** Whole days from `now` until `epochSeconds`, rounded up (0 when past). */
export const daysUntil = (epochSeconds: number | null | undefined, nowSeconds: number): number => {
	const ts = Number(epochSeconds ?? 0);
	if (!Number.isFinite(ts) || ts <= nowSeconds) return 0;
	return Math.ceil((ts - nowSeconds) / 86400);
};
