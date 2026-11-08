import { describe, expect, it } from 'vitest';

import en from './en-US/translation.json';
import zh from './zh-CN/translation.json';

describe('WanglabAI localized product copy', () => {
	it('localizes model capabilities without mixing locales', () => {
		expect({
			text: en['Supports text conversation'],
			image: en['Supports image input'],
			file: en['Supports file input'],
			generation: en['Supports image generation']
		}).toEqual({
			text: 'Supports text conversation',
			image: 'Supports image input',
			file: 'Supports file input',
			generation: 'Supports image generation'
		});
		expect({
			text: zh['Supports text conversation'],
			image: zh['Supports image input'],
			file: zh['Supports file input'],
			generation: zh['Supports image generation']
		}).toEqual({
			text: '支持文本对话',
			image: '支持图像输入',
			file: '支持文件输入',
			generation: '支持生成图片'
		});
	});

	it('uses Workspace for the user-facing project navigator', () => {
		expect({
			workspace: en.Workspace,
			create: en['Create workspace'],
			search: en['Search workspaces']
		}).toEqual({
			workspace: 'Workspace',
			create: 'Create workspace',
			search: 'Search workspaces'
		});
		expect({
			workspace: zh.Workspace,
			create: zh['Create workspace'],
			search: zh['Search workspaces']
		}).toEqual({
			workspace: '工作区',
			create: '创建工作区',
			search: '搜索工作区'
		});
	});

	it('labels the user_tags field 分组, separate from permission groups', () => {
		expect({ field: zh['User Tags'], input: zh['Enter user tags'], groups: zh.Groups }).toEqual({
			field: '分组',
			input: '输入分组',
			groups: '权限组'
		});
	});
});
