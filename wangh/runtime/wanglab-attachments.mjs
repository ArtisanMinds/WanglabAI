import { createHmac } from 'node:crypto';
import { AttachmentError } from '@deepseek-ai/dsh-attachment';
import { LocalAttachmentStore } from '@deepseek-ai/dsh-attachment-local';

// OpenWebUI owns imported originals; native uploads retain DSH's local store.
export default class WanglabAttachmentStore extends LocalAttachmentStore {
	/**
	 * Imported OpenWebUI images are fetched through the authenticated gateway.
	 * They are not objects in DSH's local ``sha256:`` store, so the optional
	 * host-path contract must report no path instead of letting the upstream
	 * LocalAttachmentStore parse the foreign reference as a local object.
	 */
	imageHostPath(ref) {
		const attachmentId = String(ref?.attachmentId ?? '');
		if (!attachmentId.startsWith('openwebui:')) {
			return super.imageHostPath(ref);
		}
		if (!/^openwebui:[a-zA-Z0-9_-]+:[a-zA-Z0-9_-]+$/.test(attachmentId)) {
			throw new AttachmentError('Invalid historical image reference.', 'INVALID_ATTACHMENT_REF');
		}
		return undefined;
	}

	async readImage(ref, signal) {
		if (!String(ref.attachmentId).startsWith('openwebui:')) {
			return super.readImage(ref, signal);
		}
		const match = /^openwebui:([a-zA-Z0-9_-]+):([a-zA-Z0-9_-]+)$/.exec(ref.attachmentId);
		if (!match) throw new AttachmentError('Invalid historical image reference.', 'INVALID_ATTACHMENT_REF');
		const secret = process.env.AGENT_RUNTIME_SECRET;
		const gateway = process.env.AGENT_HARNESS_GATEWAY_URL;
		if (!secret || !gateway) throw new Error('Historical image access requires the Wanglab runtime gateway.');
		const token = createHmac('sha256', secret).update('wanglab-agent-runtime-v1').digest('hex');
		const endpoint = new URL(`/api/v1/wanglab/dsh/internal/history/images/${match[1]}/${match[2]}`, gateway);
		const response = await fetch(endpoint, {
			headers: { authorization: `Bearer ${token}` },
			signal
		});
		if (!response.ok) {
			throw new AttachmentError(
				`Historical image could not be read (HTTP ${response.status}).`,
				response.status === 404 ? 'ATTACHMENT_NOT_FOUND' : 'ATTACHMENT_READ_FAILED'
			);
		}
		const data = new Uint8Array(await response.arrayBuffer());
		if (data.byteLength !== ref.bytes || response.headers.get('content-type')?.split(';')[0] !== ref.mediaType) {
			throw new AttachmentError('Historical image metadata changed.', 'ATTACHMENT_CORRUPT');
		}
		return { ref, data };
	}
}
