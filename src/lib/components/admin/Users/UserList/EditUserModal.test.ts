import { readFileSync } from 'node:fs';
import ts from 'typescript';
import { v4 as uuidv4 } from 'uuid';
import { creditAdjustmentValues } from '$lib/utils/subscription';
import { afterEach, describe, expect, it, vi } from 'vitest';

// Exercise the modal's async actions without loading the profile image editor
// or a browser. The production instance script supplies all action logic.
const source = readFileSync(new URL('./EditUserModal.svelte', import.meta.url), 'utf8');
const script = source.match(/<script lang="ts">([\s\S]*?)<\/script>/)![1];
const instance = ts
	.transpileModule(script, {
		compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
		transformers: {
			before: [
				(context) => (root) =>
					ts.visitEachChild(
						root,
						(node) => {
							if (ts.isImportDeclaration(node) || ts.isLabeledStatement(node)) return undefined;
							if (ts.isVariableStatement(node)) {
								return context.factory.updateVariableStatement(
									node,
									undefined,
									node.declarationList
								);
							}
							return node;
						},
						context
					)
			]
		}
	})
	.outputText.replace(/export\s*\{\s*\};?\s*$/, '');
const createInstance = new Function(
	'dependencies',
	`
const { getContext, createEventDispatcher, dayjs, localizedFormat, toast, $i18n, uuidv4,
 updateUserById, getUserById, getUserGroupsById, getUserSubscriptionStatus,
 listUserSubscriptionEvents, applySubscriptionAdjustment, extendSubscription,
 previewSubscriptionEndDate, resetSubscriptionBalance, creditAdjustmentValues } = dependencies;
${instance}
return {
 open(status, id = 'target-user') {
  selectedUser = { id, credit: Number(status.credit), name: 'Target' };
  _user = { ..._user, ...selectedUser };
  subscriptionStatus = status; syncResetCardInputs(status); subscriptionLoading = false;
 },
 draft({ credit = creditIncrease, cards = resetCardIncrease, cardType = resetCardAdjustmentType,
  periodGrant = resetCardsPerPeriodInput, grant = permanentCardGrant,
  date = manageSelection, mode = upgradeMode, endsOn = endDateInput, customDays = customAddDays } = {}) {
  creditIncrease = credit; creditIncreaseRaw = String(credit); resetCardIncrease = cards; resetCardAdjustmentType = cardType;
  resetCardsPerPeriodInput = periodGrant; permanentCardGrant = grant;
  manageSelection = date; upgradeMode = mode;
  endDateInput = endsOn; customAddDays = customDays;
 },
 changeMode: changeAdjustmentMode,
 changeCardType: changeCardAdjustmentType,
 preview: previewAdjustment,
 confirm: applyAdjustment,
 applySubscription: applySubscriptionSettings,
 resetCredit() { dangerSelection = 'reset_balance'; return applyDangerSelection(); },
 saveUser: submitHandler,
 state() { return { user: _user, status: subscriptionStatus, creditIncrease, resetCardIncrease,
  resetCardsPerPeriodInput, permanentCardGrant, adjustmentSaving, adjustmentConfirmation,
  creditAdjustmentResult, cardAdjustmentResult, manageSelection, upgradeMode, endDatePreview }; }
};
`
);

const activeStatus = (overrides = {}) => ({
	status: 'active',
	credit: '10.5',
	reset_cards: 5,
	period_reset_cards: 3,
	permanent_reset_cards: 2,
	subscription: { reset_cards_per_period: 3 },
	...overrides
});

function modal(status = activeStatus()) {
	vi.stubGlobal('localStorage', { token: 'admin-token' });
	const deps = {
		creditAdjustmentValues,
		uuidv4,
		getContext: vi.fn(),
		createEventDispatcher: () => vi.fn(),
		dayjs: { extend: vi.fn() },
		localizedFormat: {},
		toast: { error: vi.fn(), success: vi.fn() },
		$i18n: { t: (value: string) => value },
		updateUserById: vi.fn(async (..._args: any[]) => ({})),
		getUserById: vi.fn(async (..._args: any[]) => ({ credit: status.credit })),
		getUserGroupsById: vi.fn(async (..._args: any[]) => []),
		getUserSubscriptionStatus: vi.fn(async (..._args: any[]) => status),
		listUserSubscriptionEvents: vi.fn(async (..._args: any[]) => []),
		applySubscriptionAdjustment: vi.fn(),
		extendSubscription: vi.fn(async (..._args: any[]) => status),
		resetSubscriptionBalance: vi.fn(async (..._args: any[]) => status),
		previewSubscriptionEndDate: vi.fn(async (..._args: any[]) => ({
			ends_at: 1,
			creates_period: true
		}))
	};
	const view = createInstance(deps);
	view.open(status);
	return { view, deps };
}

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('admin subscription adjustments', () => {
	it('confirms only the selected credit increment and preserves staged cards and subscription settings', async () => {
		const { view, deps } = modal();
		view.draft({ credit: 2.25, cards: 4, periodGrant: 7, grant: 2 });
		view.preview('credit');
		expect(deps.applySubscriptionAdjustment).not.toHaveBeenCalled();
		expect(view.state().adjustmentConfirmation).toMatchObject({
			before: 10.5,
			after: 12.75,
			delta: 2.25
		});
		deps.applySubscriptionAdjustment.mockResolvedValue({
			status: activeStatus({ credit: '12.75' }),
			adjustment: { credit_before: '10.5', credit_after: '12.75', credit_delta: '2.25' }
		});
		await view.confirm();
		expect(deps.applySubscriptionAdjustment).toHaveBeenCalledWith('admin-token', 'target-user', {
			credit_delta: '2.25',
			expected_credit: '10.5',
			request_id: expect.any(String)
		});
		expect(view.state()).toMatchObject({
			creditIncrease: 0,
			resetCardIncrease: 4,
			resetCardsPerPeriodInput: 7,
			permanentCardGrant: 2,
			creditAdjustmentResult: { before: 10.5, after: 12.75, delta: 2.25 }
		});
		expect(deps.extendSubscription).not.toHaveBeenCalled();
	});

	it('adjusts subscription cards independently of credit and records the returned actual delta', async () => {
		const { view, deps } = modal(activeStatus({ status: 'expired' }));
		view.draft({ credit: 8, cards: 2 });
		view.preview('cards');
		deps.applySubscriptionAdjustment.mockResolvedValue({
			status: activeStatus({ status: 'expired', permanent_reset_cards: 4 }),
			adjustment: {
				permanent_reset_cards_before: 2,
				permanent_reset_cards_after: 4,
				permanent_reset_cards_delta: 2
			}
		});
		await view.confirm();
		expect(deps.applySubscriptionAdjustment).toHaveBeenCalledWith('admin-token', 'target-user', {
			permanent_reset_cards_delta: 2,
			expected_permanent_reset_cards: 2,
			request_id: expect.any(String)
		});
		expect(view.state()).toMatchObject({
			creditIncrease: 8,
			resetCardIncrease: 0,
			cardAdjustmentResult: { before: 2, after: 4, delta: 2 }
		});
	});

	it('sends period cards to their own balance and rejects expired-period additions', async () => {
		const { view, deps } = modal();
		view.draft({ cards: 2, cardType: 'period' });
		view.preview('cards');
		deps.applySubscriptionAdjustment.mockResolvedValue({
			status: activeStatus({ period_reset_cards: 5, reset_cards: 7 }),
			adjustment: {
				period_reset_cards_before: 3,
				period_reset_cards_after: 5,
				period_reset_cards_delta: 2
			}
		});
		await view.confirm();
		expect(deps.applySubscriptionAdjustment.mock.calls[0][2]).toEqual({
			period_reset_cards_delta: 2,
			expected_period_reset_cards: 3,
			request_id: expect.any(String)
		});
		view.open(activeStatus({ status: 'expired' }));
		view.draft({ cards: 2, cardType: 'period' });
		view.preview('cards');
		expect(view.state().adjustmentConfirmation).toBeNull();
	});

	it('blocks double confirmation and retries a transport failure with the same request id', async () => {
		const { view, deps } = modal();
		view.draft({ credit: 1 });
		view.preview('credit');
		let reject!: (reason: unknown) => void;
		deps.applySubscriptionAdjustment.mockImplementationOnce(
			() =>
				new Promise((_resolve, failed) => {
					reject = failed;
				})
		);
		const first = view.confirm();
		await view.confirm();
		expect(deps.applySubscriptionAdjustment).toHaveBeenCalledTimes(1);
		reject(new Error('Connection lost'));
		await first;
		const requestId = deps.applySubscriptionAdjustment.mock.calls[0][2].request_id;
		view.preview('credit');
		deps.applySubscriptionAdjustment.mockResolvedValue({
			status: activeStatus({ credit: '11.5' }),
			adjustment: { credit_before: '10.5', credit_after: '11.5', credit_delta: '1' },
			replayed: true
		});
		await view.confirm();
		expect(deps.applySubscriptionAdjustment.mock.calls[1][2].request_id).toBe(requestId);
		expect(view.state().creditIncrease).toBe(0);
	});

	it('preserves the exact decimal balance as the credit precondition', async () => {
		const { view, deps } = modal(activeStatus({ credit: '241.16689109123456789' }));
		view.draft({ credit: 1 });
		view.preview('credit');
		deps.applySubscriptionAdjustment.mockRejectedValue(new Error('offline'));
		await view.confirm();
		expect(deps.applySubscriptionAdjustment.mock.calls[0][2].expected_credit).toBe(
			'241.16689109123456789'
		);
	});

	it('refreshes a stale balance without applying and requires a new preview', async () => {
		const { view, deps } = modal();
		view.draft({ credit: 1 });
		view.preview('credit');
		const previousId = view.state().adjustmentConfirmation.requestId;
		deps.applySubscriptionAdjustment.mockRejectedValue({ code: 'balance_changed' });
		deps.getUserSubscriptionStatus.mockResolvedValue(activeStatus({ credit: '8' }));
		await view.confirm();
		expect(view.state()).toMatchObject({
			user: { credit: 8 },
			creditIncrease: 1,
			adjustmentConfirmation: null,
			adjustmentSaving: false
		});
		expect(deps.applySubscriptionAdjustment).toHaveBeenCalledTimes(1);
		view.preview('credit');
		expect(view.state().adjustmentConfirmation).toMatchObject({ before: 8, after: 9 });
		expect(view.state().adjustmentConfirmation.requestId).not.toBe(previousId);
	});

	it.each([0, -1, Number.NaN, Number.POSITIVE_INFINITY])(
		'rejects invalid credit increase %s',
		(credit) => {
			const { view } = modal();
			view.draft({ credit });
			view.preview('credit');
			expect(view.state().adjustmentConfirmation).toBeNull();
		}
	);

	it('applies days, mode, periodic policy and one-off subscription cards in one request', async () => {
		const { view, deps } = modal();
		view.draft({ date: 360, mode: 'reset', periodGrant: 1, grant: 2 });
		await view.applySubscription();
		expect(deps.extendSubscription).toHaveBeenCalledTimes(1);
		expect(deps.extendSubscription.mock.calls[0][2]).toEqual({
			upgrade_mode: 'reset',
			days: 360,
			balance_reset_interval_days: 30,
			plan: 'subscription',
			reset_cards_per_period: 1,
			permanent_reset_cards: 2,
			operation_id: expect.any(String)
		});
		expect(view.state()).toMatchObject({ permanentCardGrant: 0, manageSelection: null, upgradeMode: 'accumulate' });
	});

	it('previews explicit end dates with the chosen mode, then applies every subscription field together', async () => {
		const { view, deps } = modal();
		view.draft({
			date: 'end_date',
			endsOn: '2027-11-08',
			mode: 'reset',
			periodGrant: 0,
			grant: 2
		});
		await view.applySubscription();
		expect(deps.extendSubscription).not.toHaveBeenCalled();
		expect(deps.previewSubscriptionEndDate).toHaveBeenCalledWith(
			'admin-token',
			'target-user',
			'2027-11-08',
			undefined,
			'reset'
		);
		await view.applySubscription();
		expect(deps.extendSubscription.mock.calls[0][2]).toEqual({
			upgrade_mode: 'reset',
			ends_on: '2027-11-08',
			reset_cards_per_period: 0,
			permanent_reset_cards: 2,
			operation_id: expect.any(String)
		});
	});

	it('requires a deliberate term before submitting a reset', async () => {
		const { view, deps } = modal();
		view.draft({ mode: 'reset', periodGrant: 5 });
		await view.applySubscription();
		expect(deps.extendSubscription).not.toHaveBeenCalled();
		view.draft({ date: 'custom' });
		await view.applySubscription();
		expect(deps.extendSubscription).not.toHaveBeenCalled();
		view.draft({ date: 30 });
		await view.applySubscription();
		expect(deps.extendSubscription.mock.calls[0][2]).toEqual({
			upgrade_mode: 'reset',
			days: 30,
			balance_reset_interval_days: 30,
			plan: 'subscription',
			reset_cards_per_period: 5,
			permanent_reset_cards: 0,
			operation_id: expect.any(String)
		});
	});

	it('uses only the balance reset endpoint even with a subscription reset staged', async () => {
		const { view, deps } = modal();
		view.draft({ date: 30, mode: 'reset', grant: 2 });
		await view.resetCredit();
		expect(deps.resetSubscriptionBalance).toHaveBeenCalledWith('admin-token', 'target-user');
		expect(deps.extendSubscription).not.toHaveBeenCalled();
	});

	it('updates only subscription policy and cards when no date change was selected', async () => {
		const { view, deps } = modal();
		view.draft({ periodGrant: 5, grant: 0 });
		await view.applySubscription();
		expect(deps.extendSubscription.mock.calls[0][2]).toEqual({
			upgrade_mode: 'accumulate',
			reset_cards_per_period: 5,
			permanent_reset_cards: 0,
			operation_id: expect.any(String)
		});
	});

	it('reuses the subscription operation id after an uncertain response', async () => {
		const { view, deps } = modal();
		view.draft({ date: 360, grant: 2 });
		deps.extendSubscription.mockRejectedValueOnce(new Error('Connection lost'));
		await view.applySubscription();
		const operationId = deps.extendSubscription.mock.calls[0][2].operation_id;
		await view.applySubscription();
		expect(deps.extendSubscription.mock.calls[1][2].operation_id).toBe(operationId);
	});

	it('keeps general Save independent of every staged subscription or balance change', async () => {
		const { view, deps } = modal();
		view.draft({ credit: 2, cards: 2, date: 360, periodGrant: 5, grant: 2 });
		await view.saveUser();
		expect(deps.updateUserById.mock.calls[0][2].credit).toBeUndefined();
		expect(deps.extendSubscription).not.toHaveBeenCalled();
		expect(deps.applySubscriptionAdjustment).not.toHaveBeenCalled();
	});
});


describe('set balance adjustments', () => {
	it('sets credit to zero using the exact signed difference and the original balance', async () => {
		const { view, deps } = modal(activeStatus({ credit: '255.297118123456' }));
		view.changeMode('credit', 'set');
		expect(view.state().creditIncrease).toBe(255.297118123456);
		view.draft({ credit: 0 });
		view.preview('credit');
		expect(view.state().adjustmentConfirmation).toMatchObject({ mode: 'set', after: 0, deltaRaw: '-255.297118123456' });
		deps.applySubscriptionAdjustment.mockResolvedValue({
			status: activeStatus({ credit: '0' }),
			adjustment: { credit_before: '255.297118123456', credit_after: '0', credit_delta: '-255.297118123456' }
		});
		await view.confirm();
		expect(deps.applySubscriptionAdjustment.mock.calls[0][2]).toEqual({
			credit_delta: '-255.297118123456', expected_credit: '255.297118123456', request_id: expect.any(String)
		});
		expect(view.state().creditIncrease).toBe(0);
		view.preview('credit');
		expect(view.state().adjustmentConfirmation).toBeNull();
	});

	it.each(['period', 'permanent'])('sets only the chosen %s card balance', async (cardType) => {
		const { view, deps } = modal();
		view.changeCardType(cardType);
		view.changeMode('cards', 'set');
		const before = cardType === 'period' ? 3 : 2;
		expect(view.state().resetCardIncrease).toBe(before);
		view.draft({ cards: 0 });
		view.preview('cards');
		deps.applySubscriptionAdjustment.mockResolvedValue({
			status: activeStatus({ [cardType + '_reset_cards']: 0 }),
			adjustment: { [cardType + '_reset_cards_before']: before, [cardType + '_reset_cards_after']: 0, [cardType + '_reset_cards_delta']: -before }
		});
		await view.confirm();
		expect(deps.applySubscriptionAdjustment.mock.calls[0][2]).toEqual({
			[cardType + '_reset_cards_delta']: -before, ['expected_' + cardType + '_reset_cards']: before, request_id: expect.any(String)
		});
		expect(deps.extendSubscription).not.toHaveBeenCalled();
	});

	it('changes mode and card type without carrying an unrelated target across balances', () => {
		const { view } = modal();
		view.draft({ credit: 4 });
		view.changeMode('cards', 'set');
		expect(view.state().resetCardIncrease).toBe(2);
		view.draft({ cards: 1 });
		view.changeCardType('period');
		expect(view.state()).toMatchObject({ resetCardIncrease: 3, creditIncrease: 4 });
		view.changeMode('cards', 'increase');
		expect(view.state()).toMatchObject({ resetCardIncrease: 0, creditIncrease: 4 });
	});

	it('requires confirmation against the refreshed balance after a set conflict', async () => {
		const { view, deps } = modal(activeStatus({credit:'0.3'}));
		view.changeMode('credit', 'set');
		view.draft({credit: 0.1});
		view.preview('credit');
		const requestId = view.state().adjustmentConfirmation.requestId;
		deps.applySubscriptionAdjustment.mockRejectedValue({code:'balance_changed'});
		deps.getUserSubscriptionStatus.mockResolvedValue(activeStatus({credit:'0.2'}));
		await view.confirm();
		expect(view.state().adjustmentConfirmation).toBeNull();
		view.preview('credit');
		expect(view.state().adjustmentConfirmation).toMatchObject({expectedCredit:'0.2',after:0.1,deltaRaw:'-0.1'});
		expect(view.state().adjustmentConfirmation.requestId).not.toBe(requestId);
	});
});
