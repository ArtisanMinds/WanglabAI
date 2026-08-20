export function computeResourceConcurrency({
	sharedCpu,
	userCpu,
	sharedMemory,
	userMemory,
	maximum = 256
}) {
	const finitePositive = (value, name) => {
		if (!Number.isFinite(value) || value <= 0) {
			throw new TypeError(`${name} must be a finite positive number`);
		}
		return value;
	};
	const cpuSlots = Math.floor(
		finitePositive(sharedCpu, 'sharedCpu') / finitePositive(userCpu, 'userCpu')
	);
	const memorySlots = Math.floor(
		finitePositive(sharedMemory, 'sharedMemory') / finitePositive(userMemory, 'userMemory')
	);
	const boundedMaximum = Math.floor(finitePositive(maximum, 'maximum'));
	return Math.max(1, Math.min(boundedMaximum, cpuSlots, memorySlots));
}
