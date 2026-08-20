const { cp, mkdir, readFile, rm, writeFile } = require('node:fs/promises');
const { dirname, resolve } = require('node:path');

async function patchApiProxyJobBaselines() {
	const apiProxyPath = resolve(
		process.env.DSH_API_PROXY_ROOT ??
			'node_modules/@deepseek-ai/dsh-host-apiproxy',
		'lib/index.js'
	);
	const source = await readFile(apiProxyPath, 'utf8');
	const omittedEmptyBaseline = 'if (views.length > 0) queue.push(frame({';
	const explicitEmptyBaseline = 'if (jobs !== void 0) queue.push(frame({';
	const matches = source.split(omittedEmptyBaseline).length - 1;
	const patchedMatches = source.split(explicitEmptyBaseline).length - 1;

	if (matches === 0 && patchedMatches === 2) {
		return;
	}
	if (matches !== 2 || patchedMatches !== 0) {
		throw new Error(
			`Unexpected DSH job baseline guards: ${matches} omitted, ${patchedMatches} explicit`
		);
	}

	await writeFile(
		apiProxyPath,
		source.replaceAll(
			omittedEmptyBaseline,
			explicitEmptyBaseline
		),
		'utf8'
	);
}

async function main() {
	const source = resolve(
		process.argv[2] ??
			process.env.DSH_PACKAGE_ROOT
				? resolve(process.env.DSH_PACKAGE_ROOT, 'config/agent-presets/standard')
				: 'node_modules/@deepseek-ai/dsh/config/agent-presets/standard'
	);
	const destination = resolve(
		process.argv[3] ??
			process.env.DSH_PACKAGE_ROOT
				? resolve(process.env.DSH_PACKAGE_ROOT, 'config/agent-presets/wanglab')
				: 'node_modules/@deepseek-ai/dsh/config/agent-presets/wanglab'
	);

	await patchApiProxyJobBaselines();

	await rm(destination, { recursive: true, force: true });
	await mkdir(dirname(destination), { recursive: true });
	await cp(source, destination, { recursive: true });

	const compositionPath = resolve(destination, 'agent.cordis.yml');
	const composition = await readFile(compositionPath, 'utf8');
	const jobsRow = [
		'- id: tool-jobs',
		"  name: '@deepseek-ai/dsh-tool-jobs'"
	].join('\n');
	const quietJobsRow = [
		jobsRow,
		'  config:',
		'    completionDelivery: quiet'
	].join('\n');
	const jobsMatches = composition.split(jobsRow).length - 1;

	if (jobsMatches !== 1) {
		throw new Error(
			`Expected exactly one DSH standard tool-jobs row, found ${jobsMatches}`
		);
	}

	await writeFile(
		compositionPath,
		composition.replace(jobsRow, quietJobsRow),
		'utf8'
	);
	await writeFile(
		resolve(destination, 'preset.yml'),
		[
			'name: Wanglab Harness',
			'description: WanglabAI agent with files, shell, skills, jobs, subagents, workflows, and DSH compaction.',
			'order: 0',
			''
		].join('\n'),
		'utf8'
	);
}

main().catch((error) => {
	console.error(error);
	process.exitCode = 1;
});
