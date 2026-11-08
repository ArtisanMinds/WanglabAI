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
