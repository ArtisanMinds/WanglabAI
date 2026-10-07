type ExportMessage = {
	role?: string;
	content?: string;
	reasoning?: string;
	files?: Array<{ type?: string; name?: string; url?: string }>;
	tools?: Array<{ name?: string; content?: string; files?: ExportMessage['files'] }>;
	error?: { content?: string };
};

const roleLabel = (role: string) =>
	role === 'user' ? 'USER' : role === 'assistant' ? 'ASSISTANT' : role.toUpperCase() || 'MESSAGE';

export const conversationDownloadFilename = (title: string) => {
	const clean = Array.from(String(title || 'Conversation').replace(/[\r\n]+/g, ' ').replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_').trim())
		.slice(0, 60).join('') || 'Conversation';
	return `chat-${clean}.md`;
};

/** Format the server's rendered conversation projection without exposing DSH events. */
export const formatConversationAsMarkdown = (title: string, messages: ExportMessage[], origin = '') => {
	const fileLink = (file: NonNullable<ExportMessage['files']>[number]) => {
		if (!file.url) return '';
		const url = origin && file.url.startsWith('/') ? new URL(file.url, origin).href : file.url;
		const label = (file.name || (file.type === 'image' ? 'Image' : 'Attachment')).replace(/[\\[\]]/g, '\\$&');
		return `${file.type === 'image' ? '!' : ''}[${label}](<${url.replace(/</g, '%3C').replace(/>/g, '%3E')}>)`;
	};
	const sections = [`# ${(title || 'Conversation').replace(/[\r\n\u2028\u2029]+/g, ' ')}`];
	for (const message of messages) {
		const body: string[] = [];
		if (message.content?.trim()) body.push(message.content.trim());
		if (message.reasoning?.trim()) body.push(`> **Thinking**\n> ${message.reasoning.trim().replace(/\n/g, '\n> ')}`);
		for (const tool of message.tools ?? []) {
			const result = tool.content?.trim();
			body.push(`**Tool: ${tool.name || 'Tool'}**${result ? `\n\n${result}` : ''}`);
			body.push(...(tool.files ?? []).map(fileLink).filter(Boolean));
		}
		if (message.error?.content?.trim()) body.push(`> **Error**\n> ${message.error.content.trim().replace(/\n/g, '\n> ')}`);
		for (const file of message.files ?? []) {
			if (file.url) body.push(fileLink(file));
		}
		if (body.length) sections.push(`### ${roleLabel(message.role || '')}\n\n${body.join('\n\n')}`);
	}
	return `${sections.join('\n\n')}\n`;
};
