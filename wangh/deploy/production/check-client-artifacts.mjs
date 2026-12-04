/** Check packaged browser factories against the runtime's chunk-loading rules. */
import assert from 'node:assert/strict';
import { existsSync, readFileSync, readdirSync, realpathSync } from 'node:fs';
import { resolve } from 'node:path';
import ts from 'typescript';

const root = resolve(process.argv[2] ?? '');
assert(process.argv.length === 3, 'Usage: check-client-artifacts.mjs DEPLOYED_RUNTIME');
const scope = resolve(root, 'node_modules/@deepseek-ai');
assert(existsSync(scope), 'The deployed runtime has no @deepseek-ai package scope');
const modules = resolve(root, 'node_modules');
const packagePaths = readdirSync(modules).filter(name => !name.startsWith('.')).flatMap(name =>
	name.startsWith('@')
		? readdirSync(resolve(modules, name)).map(child => `${name}/${child}`)
		: [name]);
const seen = new Set();
const violations = [];
let packages = 0;
let files = 0;
let asyncChunks = 0;

for (const name of packagePaths.sort()) {
	const lib = resolve(modules, name, 'lib');
	if (!existsSync(lib)) continue;
	const artifacts = readdirSync(lib).filter(file => /^client(?:\.[\w.-]+)?\.js$/.test(file));
	if (artifacts.length === 0) continue;
	packages++;
	for (const file of artifacts) {
		const path = realpathSync(resolve(lib, file));
		if (seen.has(path)) continue;
		seen.add(path);
		files++;
		const source = ts.createSourceFile(file, readFileSync(path, 'utf8'), ts.ScriptTarget.Latest, true, ts.ScriptKind.JS);
		function visit(node) {
			if (ts.isCallExpression(node) && node.arguments.length === 1 && ts.isStringLiteralLike(node.arguments[0])) {
				const specifier = node.arguments[0].text;
				const sync = ts.isIdentifier(node.expression) && node.expression.text === 'require';
				const async = ts.isPropertyAccessExpression(node.expression)
					&& ts.isIdentifier(node.expression.expression) && node.expression.expression.text === 'require'
					&& node.expression.name.text === 'async';
				if (specifier.startsWith('./') && (sync || async)) {
					if (sync) violations.push(`${name}/${file}: synchronous relative require ${specifier}`);
					else if (!/^\.\/client\.[A-Za-z0-9][\w.-]*\.js$/.test(specifier) || !existsSync(resolve(lib, specifier))) {
						violations.push(`${name}/${file}: unavailable asynchronous chunk ${specifier}`);
					} else asyncChunks++;
				}
			}
			ts.forEachChild(node, visit);
		}
		visit(source);
	}
}

assert(files > 0, 'No packaged client artifacts were checked');
assert.deepEqual(violations, [], 'Packaged client artifacts cannot be loaded by the browser module system');
console.log(JSON.stringify({ passed: true, packages, files, asyncChunks }));
