import { describe, expect, it } from 'vitest';
import { conversationDownloadFilename, formatConversationAsMarkdown } from './chatExport';

describe('conversation Markdown download', () => {
	it('normalizes and bounds download filenames without splitting Unicode characters', () => {
		const filename = conversationDownloadFilename('line\n😀'.repeat(80));
		expect(filename).toMatch(/^chat-line 😀/);
		expect(new TextEncoder().encode(filename).length).toBeLessThan(255);
		expect(filename).toBe(new TextDecoder().decode(new TextEncoder().encode(filename)));
		expect(conversationDownloadFilename('😀'.repeat(200))).toBe(`chat-${'😀'.repeat(60)}.md`);
		expect(formatConversationAsMarkdown('first\nsecond', [{ role: 'user', content: 'line 1\nline 2' }])).toBe('# first second\n\n### USER\n\nline 1\nline 2\n');
	});
	it('preserves code, tables, Unicode and images while excluding transport state', () => {
		const content = 'Result 😀\n\n```js\nconst x = "rpc/event";\n```\n\n| A | B |\n|---|---|\n| 1 | 2 |';
		const message = {
			role: 'assistant', content, reasoning: 'Check\nthen answer',
			tools: [{ name: 'read', content: 'Actual file content', files: [{ type: 'image', name: 'plot.png', url: '/tool/image' }], id: 'private-call-id', status: 'completed' }],
			files: [{ type: 'image', name: 'a[b].png', url: '/attachments/image%2Fa' }],
			id: 'private-message-id', timestamp: 123, done: true, rpc: 'private-rpc'
		};
		const result = formatConversationAsMarkdown('实验记录', [{ role: 'user', content: 'Question' }, message], 'https://example.test');
		expect(result).toContain(content);
		expect(result).toContain('# 实验记录');
		expect(result.indexOf('### USER')).toBeLessThan(result.indexOf('### ASSISTANT'));
		expect(result).toContain('> Check\n> then answer');
		expect(result).toContain('Actual file content');
		expect(result).toContain('![plot.png](<https://example.test/tool/image>)');
		expect(result).toContain('![a\\[b\\].png](<https://example.test/attachments/image%2Fa>)');
		expect(result).not.toContain('private-');
	});
});
