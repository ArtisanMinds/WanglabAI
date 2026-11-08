import { describe, expect, it } from 'vitest';

import {
	PERMANENT_END_DATE,
	daysUntil,
	formatResetTime,
	resetCardBlockReason,
	subscriptionEventLabel,
	subscriptionEventLabelShort,
	usageDailySeries,
	usageModelSlices
} from './subscription';

const active = (cards: number, quota = 256) => ({
	status: 'active',
	reset_cards: cards,
	balance_reset: { reset_credit: quota }
});

describe('reset card availability', () => {
	it('allows a card only while active, holding a card and below the quota', () => {
		expect(resetCardBlockReason(active(1), '12.5')).toBeNull();
		expect(resetCardBlockReason(active(0), 12)).toBe('no_card');
		expect(resetCardBlockReason(active(2), 256)).toBe('full');
		expect(resetCardBlockReason(active(2), '300')).toBe('full');
		expect(resetCardBlockReason({ ...active(2), status: 'expired' }, 0)).toBe('inactive');
		expect(resetCardBlockReason({ status: 'none', reset_cards: 3 }, 0)).toBe('inactive');
		expect(resetCardBlockReason(active(1, 0), 0)).toBe('inactive');
		expect(resetCardBlockReason(null, 0)).toBe('inactive');
	});
});

describe('reset card event labels', () => {
	it('labels every reset card action in both languages', () => {
		const t = (key: string) => `t:${key}`;
		expect(subscriptionEventLabel('reset_card_used', t)).toBe('t:Reset card used');
		expect(subscriptionEventLabel('reset_cards_granted', t)).toBe('t:Reset cards granted');
		expect(subscriptionEventLabelShort('reset_card_used', 'zh-CN')).toBe('使用重置卡');
		expect(subscriptionEventLabelShort('reset_cards_granted', 'zh-CN')).toBe('增加重置卡');
		expect(subscriptionEventLabelShort('end_date_set', 'zh-CN')).toBe('设定到期日');
		expect(subscriptionEventLabel('end_date_set', t)).toBe('t:End date set');
		expect(subscriptionEventLabelShort('reset_cards_policy_updated', 'en-US')).toBe(
			'Cards per period'
		);
	});
});

describe('usage chart data', () => {
	it('keeps paid models, labels the other bucket and drops zero-cost rows', () => {
		expect(
			usageModelSlices(
				[
					{ id: 'gpt', name: 'GPT', cost: 6, requests: 6 },
					{ id: 'free', name: 'Free', cost: 0, requests: 3 },
					{ id: null, name: null, other: true, cost: 0.5, requests: 2 }
				],
				'Other'
			)
		).toEqual([
			{ name: 'GPT', value: 6, requests: 6 },
			{ name: 'Other', value: 0.5, requests: 2 }
		]);
		expect(usageModelSlices(undefined, 'Other')).toEqual([]);
	});

	it('turns the day series into short date labels', () => {
		expect(
			usageDailySeries([
				{ date: '2026-09-16', cost: 1.5, requests: 2 },
				{ date: '2026-09-17', cost: 0, requests: 0 }
			])
		).toEqual({ labels: ['09-16', '09-17'], costs: [1.5, 0], requests: [2, 0] });
	});
});

describe('card expiry and end date helpers', () => {
	it('formats 06:00 Asia/Shanghai boundaries and counts days left', () => {
		// 2026-10-02 06:00 Asia/Shanghai
		expect(formatResetTime(1790892000)).toBe('2026-10-02 06:00');
		expect(formatResetTime(4102351200)).toBe('2099-12-31 06:00');
		expect(formatResetTime(null)).toBe('-');
		expect(daysUntil(1790892000, 1790892000 - 17 * 86400)).toBe(17);
		expect(daysUntil(1790892000, 1790892000 - 16.5 * 86400)).toBe(17);
		expect(daysUntil(1790892000, 1790892000 + 1)).toBe(0);
		expect(PERMANENT_END_DATE).toBe('2099-12-31');
	});
});
