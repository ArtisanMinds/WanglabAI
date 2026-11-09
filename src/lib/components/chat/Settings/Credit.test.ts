import { readFileSync } from 'node:fs';
import { parse, preprocess } from 'svelte/compiler';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';
import { formatCredit, formatResetTime, resetCardBlockReason } from '$lib/utils/subscription';

const source = readFileSync(new URL('./Credit.svelte', import.meta.url), 'utf8');
const script = source.match(/<script lang="ts">([\s\S]*?)<\/script>/)![1];
const ast = ts.createSourceFile('Credit.ts', script, ts.ScriptTarget.Latest, true);
const declaration = ast.statements.find(
	(node) =>
		ts.isVariableStatement(node) &&
		node.declarationList.declarations.some(
			(item) => item.name.getText(ast) === 'buildResetCardView'
		)
);
if (!declaration) throw new Error('Missing personal reset-card view builder');
const buildView = new Function(
	'formatCredit',
	'formatResetTime',
	ts.transpileModule(`${declaration.getText(ast)}\nreturn buildResetCardView;`, {
		compilerOptions: { target: ts.ScriptTarget.ES2022 }
	}).outputText
)(formatCredit, formatResetTime);

const translator = {
	t: (key: string, params: Record<string, unknown> = {}) =>
		key.replace(/\{\{(\w+)\}\}/g, (_, name) => String(params[name]))
};
const active = {
	status: 'active',
	reset_cards: 5,
	period_reset_cards: 2,
	permanent_reset_cards: 3,
	reset_cards_expires_at: 1790892000,
	timezone: 'Asia/Shanghai',
	balance_reset: { reset_credit: 256 }
};

const markup = (
	await preprocess(source, {
		script: ({ content }) => ({
			code: ts.transpileModule(content, {
				compilerOptions: { target: ts.ScriptTarget.ES2022 }
			}).outputText
		})
	})
).code;

describe('personal reset card balances and confirmation', () => {
	it('keeps explanatory notes in the shared Tooltip component', () => {
		const notes = [
			'Available during an active subscription.',
			'Reset cards need an active subscription.',
			'Balance is already at the full quota.'
		];
		const found = new Set<string>();
		function visit(node: any, inTooltipContent = false) {
			if (!node || typeof node !== 'object') return;
			if (node.type === 'InlineComponent' && node.name === 'Tooltip') {
				for (const attribute of node.attributes) {
					visit(attribute, attribute.name === 'content');
				}
				for (const child of node.children) visit(child);
				return;
			}
			if (node.type === 'MustacheTag') {
				for (const note of notes) {
					if (markup.slice(node.start, node.end).includes(note)) {
						expect(inTooltipContent, `${note} must remain a tooltip`).toBe(true);
						found.add(note);
					}
				}
			}
			for (const value of Object.values(node)) {
				if (Array.isArray(value)) value.forEach((child) => visit(child, inTooltipContent));
				else if (value && typeof value === 'object') visit(value, inTooltipContent);
			}
		}
		visit(parse(markup).html);
		expect([...found].sort()).toEqual(notes.sort());
	});

	it('separates balances, limits the expiry to period cards and confirms period cards first', () => {
		const view = buildView(active, 256, translator);
		expect(view).toMatchObject({
			period: 2,
			permanent: 3,
			total: 5,
			periodExpiry: 'Expire at 2026-10-02 06:00'
		});
		expect(view.confirmation).toBe(
			'Use 1 period reset card? 5 reset cards are currently usable.\n\n' +
				"Your balance returns to this period's full quota 256. The next automatic update time does not change."
		);
	});

	it('switches confirmation to a subscription card after period cards are exhausted', () => {
		const view = buildView({ ...active, reset_cards: 3, period_reset_cards: 0 }, 256, translator);
		expect(view).toMatchObject({ period: 0, permanent: 3, total: 3, periodExpiry: '' });
		expect(view.confirmation).toContain(
			'Use 1 subscription reset card? 3 reset cards are currently usable.'
		);
	});

	it('shows retained subscription card balances while preventing use without an active subscription', () => {
		const status = { ...active, status: 'expired', reset_cards: 3, period_reset_cards: 0 };
		expect(buildView(status, 0, translator)).toMatchObject({
			period: 0,
			permanent: 3,
			total: 3,
			periodExpiry: ''
		});
		expect(resetCardBlockReason(status, 0)).toBe('inactive');
		expect(resetCardBlockReason(active, 256)).toBe('full');
		expect(resetCardBlockReason(active, 20)).toBeNull();
	});

	it('supports the existing period-only response during a frontend/backend rollout', () => {
		const { period_reset_cards, permanent_reset_cards, ...legacy } = active;
		expect(buildView(legacy, 256, translator)).toMatchObject({ period: 5, permanent: 0, total: 5 });
		expect(buildView(null, 0, translator)).toMatchObject({ period: 0, permanent: 0, total: 0 });
	});
});
