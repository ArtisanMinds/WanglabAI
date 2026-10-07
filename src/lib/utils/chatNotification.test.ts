import { describe, expect, it } from 'vitest';
import { completionNotificationContent } from './chatNotification';

describe('completion notifications', () => {
	it('shows a localized completion message for image replies instead of Markdown or URLs', () => {
		expect(completionNotificationContent('![Generated Image](/api/v1/files/image/content)\n\n[Download](/api/v1/files/image/content?attachment=true)', '回复完成', '图片生成完成')).toBe('图片生成完成');
	});
	it('shows readable text for Markdown replies and falls back for an empty result', () => {
		expect(completionNotificationContent('## 完成\n\n已**生成**[文件](https://example.com/file)。', '回复完成', '图片生成完成')).toBe('完成 已生成文件。');
		expect(completionNotificationContent('', '回复完成', '图片生成完成')).toBe('回复完成');
	});
});
