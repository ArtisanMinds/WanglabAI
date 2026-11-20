import { describe, expect, it } from 'vitest';
import zh from '$lib/i18n/locales/zh-CN/translation.json';
import { MARKET_CATEGORIES, MARKET_SKILLS, createMarketSearch } from './skill-market';

const english = (key: string) => key;
const chinese = (key: string) => (zh as Record<string, string>)[key] || key;
const ids = (query: string, translate = chinese) =>
	createMarketSearch(translate)(query).map((skill) => skill.id);

describe('skill market search', () => {
	it('translates the catalogue only on the first nonblank query', () => {
		let calls = 0;
		const search = createMarketSearch(key => { calls++; return chinese(key); });
		search(' ');
		expect(calls).toBe(0);
		search('财报');
		const firstQuery = calls;
		expect(firstQuery).toBeGreaterThan(0);
		search('同行');
		expect(calls).toBe(firstQuery);
	});
	it('places the two financial analysis actions first and requests subagents only for them', () => {
		const skill = MARKET_SKILLS.find((item) => item.id === 'investment-assistant')!;
		const reports = skill.examples.filter((item) => 'enableSubagents' in item && item.enableSubagents);
		expect(reports).toEqual(skill.examples.slice(0, 2));
		expect(reports.map((item) => item.title)).toEqual(['Analyze financial statements', 'Compare industry peers']);
	});

	it('places every skill in exactly one known section', () => {
		const known = new Set(MARKET_CATEGORIES.map((category) => category.id));
		expect(MARKET_SKILLS.every((skill) => known.has(skill.category))).toBe(true);
	});

	it.each([
		['流程图', 'drawio-diagram'],
		['思维导图', 'excalidraw-diagram'],
		['柱状图', 'smart-charts'],
		['自选股', 'investment-assistant'],
		['watchlist', 'investment-assistant'],
		['财报', 'investment-assistant'],
		['financial report', 'investment-assistant'],
		['答辩', 'ppt-gen'],
		['幻灯片', 'ppt-gen'],
		['文献综述', 'paper-write'],
		['权利要求', 'patent-write'],
		['宣传片', 'video-production'],
		['分镜', 'short-drama'],
		['公众号', 'wechat-article-writer'],
		['会议纪要', 'gongwen-skill'],
		['周报', 'md-report-summary']
	])('ranks %s to %s first', (query, id) => {
		expect(ids(query)[0]).toBe(id);
	});

	it('matches English source text and full-width input in the Chinese UI', () => {
		expect(ids('flowchart')[0]).toBe('drawio-diagram');
		expect(ids('ＰＰＴ')[0]).toBe('ppt-gen');
		expect(ids('Weekly Report', english)[0]).toBe('md-report-summary');
	});

	it('requires every term and returns nothing for blank or unknown queries', () => {
		expect(ids('汇报')).toEqual(expect.arrayContaining(['ppt-gen', 'md-report-summary']));
		expect(ids('汇报 周报')).toEqual(['md-report-summary']);
		expect(ids('  ')).toEqual([]);
		expect(ids('不存在的任务xyz')).toEqual([]);
	});
});
