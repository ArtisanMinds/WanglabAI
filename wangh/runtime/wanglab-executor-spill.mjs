import { SpillLocator, SpillStore } from '@deepseek-ai/dsh-spill';

export default class WanglabExecutorSpillStore extends SpillStore {
	static inject = ['fs'];

	async saveText(input) {
		const saved = await this.ctx.fs.request('spillText', {
			ownerSessionId: input.owner.sessionId,
			suggestedName: input.suggestedName,
			content: input.content
		});
		return {
			locator: SpillLocator(saved.path),
			bytes: saved.bytes,
			retrievalHint: 'Use read with offset/limit, or grep this path to search within it.'
		};
	}
}
