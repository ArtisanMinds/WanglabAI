import assert from 'node:assert/strict';
import test from 'node:test';

import { computeResourceConcurrency } from '../src/resources.js';

test('default pool is bounded by the 16 CPU shared limit', () => {
	assert.equal(
		computeResourceConcurrency({
			sharedCpu: 16,
			userCpu: 4,
			sharedMemory: 32 * 1024 ** 3,
			userMemory: 4 * 1024 ** 3
		}),
		4
	);
});

test('memory can be the tighter admission bound', () => {
	assert.equal(
		computeResourceConcurrency({
			sharedCpu: 32,
			userCpu: 2,
			sharedMemory: 8 * 1024 ** 3,
			userMemory: 4 * 1024 ** 3
		}),
		2
	);
});

test('resource admission always retains one recovery slot', () => {
	assert.equal(
		computeResourceConcurrency({
			sharedCpu: 1,
			userCpu: 4,
			sharedMemory: 1024,
			userMemory: 4096
		}),
		1
	);
});

test('fractional resource ratios are floored independently', () => {
	assert.equal(
		computeResourceConcurrency({
			sharedCpu: 10,
			userCpu: 3,
			sharedMemory: 11,
			userMemory: 4
		}),
		2
	);
});

test('invalid resource limits fail closed', () => {
	assert.throws(
		() =>
			computeResourceConcurrency({
				sharedCpu: 16,
				userCpu: 0,
				sharedMemory: 32,
				userMemory: 4
			}),
		/userCpu must be a finite positive number/
	);
	assert.throws(
		() =>
			computeResourceConcurrency({
				sharedCpu: Number.NaN,
				userCpu: 4,
				sharedMemory: 32,
				userMemory: 4
			}),
		/sharedCpu must be a finite positive number/
	);
});
