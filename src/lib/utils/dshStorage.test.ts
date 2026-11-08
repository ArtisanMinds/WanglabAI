import { afterEach, expect, it } from 'vitest';
import { dshStorageKey } from '../../../wangh/dsh/packages/client/connection/src/client/embed';
import { clearDshUserStorage, dshUserStoragePrefix } from './dshStorage';

const host = globalThis as { __DSH_STORAGE_NAMESPACE__?: unknown };
afterEach(() => {
	delete host.__DSH_STORAGE_NAMESPACE__;
});

function memoryStorage(entries: Record<string, string>): Storage {
	const data = new Map(Object.entries(entries));
	return {
		get length() {
			return data.size;
		},
		key: (index: number) => [...data.keys()][index] ?? null,
		getItem: (key: string) => data.get(key) ?? null,
		setItem: (key: string, value: string) => void data.set(key, value),
		removeItem: (key: string) => void data.delete(key),
		clear: () => data.clear()
	};
}

it('matches the key DSH writes for an embedded chat namespace', () => {
	// dsh_web.py injects `wangh:<user_id>:<chat_id>`; DSH places its persisted names below it.
	host.__DSH_STORAGE_NAMESPACE__ = 'wangh:user-a:chat-1';
	const key = dshStorageKey('dsh.conversation.s1');
	expect(key).toBe('dsh.wangh:user-a:chat-1.conversation.s1');
	expect(key.startsWith(dshUserStoragePrefix('user-a'))).toBe(true);
	const storage = memoryStorage({ [key]: '{"text":"draft"}' });
	expect(clearDshUserStorage('user-a', storage)).toBe(1);
	expect(storage.getItem(key)).toBeNull();
});

it('removes only the signed-out user namespace', () => {
	const storage = memoryStorage({
		token: 'jwt',
		'dsh.wangh:user-a:chat-1.conversation.s1': '{"text":"draft"}',
		'dsh.wangh:user-a:chat-2.conversation.view.s2': '"compact"',
		'dsh.wangh:user-ab:chat-3.conversation.s3': '{"text":"other user"}',
		'dsh.wangh:user-b:chat-4.conversation.s4': '{"text":"other user"}',
		'dsh.sidebar-right.v1.s1': '{}',
		locale: 'zh-CN'
	});

	expect(clearDshUserStorage('user-a', storage)).toBe(2);
	expect(storage.getItem('dsh.wangh:user-a:chat-1.conversation.s1')).toBeNull();
	expect(storage.getItem('dsh.wangh:user-a:chat-2.conversation.view.s2')).toBeNull();
	expect(storage.getItem('dsh.wangh:user-ab:chat-3.conversation.s3')).not.toBeNull();
	expect(storage.getItem('dsh.wangh:user-b:chat-4.conversation.s4')).not.toBeNull();
	expect(storage.getItem('dsh.sidebar-right.v1.s1')).toBe('{}');
	expect(storage.getItem('token')).toBe('jwt');
	expect(storage.getItem('locale')).toBe('zh-CN');
});

it('does nothing without a user id or usable storage', () => {
	const storage = memoryStorage({ 'dsh.wangh:user-a:chat-1.conversation.s1': 'x' });
	expect(clearDshUserStorage(undefined, storage)).toBe(0);
	expect(clearDshUserStorage('  ', storage)).toBe(0);
	expect(storage.length).toBe(1);
	const broken = {
		get length(): number {
			throw new Error('SecurityError');
		}
	} as unknown as Storage;
	expect(clearDshUserStorage('user-a', broken)).toBe(0);
});
