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

/** Internal migration provenance stays in the audit record, outside display copy. */
export const subscriptionDisplayNote = (note: string | null | undefined): string => {
	const value = (note ?? '').trim();
	return /^(?:manual\s+)?(?:backfill|migration)\b/i.test(value) ? '' : value;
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
		default:
			return action || '-';
	}
};

export const isZhLang = (lang: string | null | undefined): boolean => {
	return String(lang || '')
		.toLowerCase()
		.startsWith('zh');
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
		default:
			return action || '-';
	}
};
