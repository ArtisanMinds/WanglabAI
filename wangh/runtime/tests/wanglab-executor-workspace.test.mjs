import assert from 'node:assert/strict';
import { test } from 'node:test';
import { executionCwd, executionPath, executionSpec, executorHomePath } from '../wanglab-executor-workspace.mjs';

const route = { native_cwd: '/workspace/chat', cwd: '/workspace/folder' };

test('folder execution changes default cwd and sandbox grants without changing command text', () => {
	const spec = { cwd: '/workspace/chat/sub', argv: ['landlock-run', '--ro', '/', '--rw', '/tmp', '--rw', '/workspace/chat', '--', 'sh', '-c', 'cat /workspace/chat/a'] };
	const effective = executionSpec(spec, route);
	assert.equal(effective.cwd, '/workspace/folder/sub');
	assert.deepEqual(effective.argv, ['landlock-run', '--ro', '/', '--rw', '/tmp', '--rw', '/workspace/folder', '--', 'sh', '-c', 'cat /workspace/chat/a']);
	assert.equal(spec.cwd, '/workspace/chat/sub');
	assert.equal(spec.argv[6], '/workspace/chat');
});

test('ordinary sessions, unrelated targets, and invalid paths keep the executor validation input', () => {
	for (const path of ['/workspace/chat-peer/a', '/tmp/a', '/workspace/chat/../foreign', '/workspace/chat/\\bad', '/workspace/chat/\0bad']) {
		assert.equal(executionPath(path, route), path);
	}
	assert.equal(executionPath('/workspace/chat', route), '/workspace/folder');
	const spec = { cwd: '/workspace/chat', argv: ['sh'] };
	assert.equal(executionSpec(spec, { cwd: '/workspace/chat' }), spec);
});

test('imports preserve legacy cwd for receipt collision aliases while sandbox grants use the shared root', () => {
	const imported = { ...route, workspace_imported: true };
	assert.equal(executionCwd('/workspace/chat/data', imported), '/workspace/chat/data');
	const spec = { cwd: '/workspace/chat/data', argv: ['landlock-run', '--rw', '/workspace/chat', '--', 'cat', '/workspace/chat/data/a'] };
	const effective = executionSpec(spec, imported);
	assert.equal(effective.cwd, '/workspace/chat/data');
	assert.deepEqual(effective.argv, ['landlock-run', '--rw', '/workspace/folder', '--', 'cat', '/workspace/chat/data/a']);
	assert.equal(executionCwd('/workspace/chat/data', route), '/workspace/folder/data');
});

test('only a requested path that is ~ or starts with ~/ begins at the Executor home', () => {
	assert.equal(executorHomePath('~'), '/home/user');
	assert.equal(executorHomePath('~/'), '/home/user/');
	assert.equal(executorHomePath('~/link/../a.txt'), '/home/user/link/../a.txt');
	for (const literal of ['~user/x.txt', 'a/~/b.txt', '~\\note.txt', '/abs/~/x', './~', '', undefined]) {
		assert.equal(executorHomePath(literal), literal);
	}
});

test('moves bwrap workspace binds after a folder move, leaving the system mounts and command', () => {
	const route = { native_cwd: '/workspace/chat', cwd: '/workspace/folder' };
	const spec = { cwd: '/workspace/chat', argv: ['/usr/bin/bwrap', '--ro-bind', '/', '/', '--dev', '/dev', '--tmpfs', '/tmp',
		'--bind', '/workspace/chat', '/workspace/chat', '--', 'bash', '-c', 'ls /workspace/chat'] };
	const effective = executionSpec(spec, route);
	assert.equal(effective.cwd, '/workspace/folder');
	assert.deepEqual(effective.argv, ['/usr/bin/bwrap', '--ro-bind', '/', '/', '--dev', '/dev', '--tmpfs', '/tmp',
		'--bind', '/workspace/folder', '/workspace/folder', '--', 'bash', '-c', 'ls /workspace/chat']);
});
