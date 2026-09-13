const MONTH_NAMES = [
	'January', 'February', 'March', 'April', 'May', 'June',
	'July', 'August', 'September', 'October', 'November', 'December'
];

/** Read chat activity in seconds, including records written by the millisecond regression. */
export function chatTimestampSeconds(timestamp: number | null | undefined): number {
	if (!Number.isFinite(timestamp) || !timestamp || timestamp < 0) return 0;
	return Math.floor(timestamp >= 100_000_000_000 ? timestamp / 1000 : timestamp);
}

/** Group activity by the viewer's local calendar, including month and year boundaries. */
export function getTimeRange(timestamp: number, nowMs = Date.now()): string {
	const now = new Date(nowMs);
	const date = new Date(chatTimestampSeconds(timestamp) * 1000);
	const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
	const day = Date.UTC(date.getFullYear(), date.getMonth(), date.getDate());
	const days = (today - day) / 86_400_000;
	if (days <= 0) return 'Today';
	if (days === 1) return 'Yesterday';
	if (days <= 7) return 'Previous 7 days';
	if (days <= 30) return 'Previous 30 days';
	return now.getFullYear() === date.getFullYear()
		? MONTH_NAMES[date.getMonth()]
		: date.getFullYear().toString();
}
