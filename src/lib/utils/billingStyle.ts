export const BILLING_CHART_COLORS = [
	'#3B82F6',
	'#10B981',
	'#F59E0B',
	'#EF4444',
	'#8B5CF6',
	'#EC4899',
	'#06B6D4',
	'#84CC16',
	'#F97316',
	'#6366F1'
];

export const usageProgressColor = (used: number): string =>
	'hsl(' + Math.round(120 * (1 - Math.max(0, Math.min(1, used)))) + ', 70%, 50%)';

export const billingLogUrl = (
	range: { start: number; end: number } | null,
	filter: { query?: string; userId?: string; userName?: string } = {}
): string => {
	const params = new URLSearchParams();
	if (range) {
		params.set('start_time', String(range.start));
		params.set('end_time', String(range.end));
	}
	if (filter.query) params.set('query', filter.query);
	if (filter.userId) params.set('user_id', filter.userId);
	if (filter.userName) params.set('user_name', filter.userName);
	return `/admin/users/billingLog?${params}`;
};
