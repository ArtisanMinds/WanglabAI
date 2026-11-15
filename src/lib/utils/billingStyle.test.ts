import { describe, expect, it } from 'vitest';
import { billingLogUrl } from './billingStyle';

describe('billing record drilldown', () => {
	it('carries the exact day boundaries and account independently of display name', () => {
		const url = new URL(billingLogUrl({ start: 1789455600, end: 1789542000 }, {
			userId: 'account-a', userName: '同名用户', query: 'model & tool'
		}), 'https://example.test');
		expect(url.pathname).toBe('/admin/users/billingLog');
		expect(Object.fromEntries(url.searchParams)).toEqual({
			start_time: '1789455600', end_time: '1789542000',
			user_id: 'account-a', user_name: '同名用户', query: 'model & tool'
		});
	});
});
