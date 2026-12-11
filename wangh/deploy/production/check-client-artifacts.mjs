/** Check packaged browser factories against the runtime's chunk-loading rules. */
import assert from 'node:assert/strict';
import { existsSync, readFileSync, readdirSync, realpathSync } from 'node:fs';
import { resolve } from 'node:path';
import ts from 'typescript';

/* Parser and entry-carried chunk resolution adapted from DeepSeek scripts/publint-all.ts.
MIT License

Copyright (c) 2026 DeepSeek

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
const CLIENT_CHUNK_FILE = /^client\.[A-Za-z0-9][A-Za-z0-9._-]*\.js$/;
const root = resolve(process.argv[2] ?? '');
assert(process.argv.length === 3, 'Usage: check-client-artifacts.mjs DEPLOYED_RUNTIME');
const modules = resolve(root, 'node_modules');
assert(existsSync(resolve(modules, '@deepseek-ai')), 'The deployed runtime has no @deepseek-ai package scope');
const packagePaths = readdirSync(modules).filter(name => !name.startsWith('.')).flatMap(name =>
 name.startsWith('@') ? readdirSync(resolve(modules, name)).map(child => name + '/' + child) : [name]);
const seen = new Set();
const violations = [];
let packages = 0;
let files = 0;
let asyncChunks = 0;
for (const name of packagePaths.sort()) {
 const packagePath = resolve(modules, name);
 assert(existsSync(packagePath), 'Unresolved public package link: ' + packagePath);
 const lib = resolve(packagePath, 'lib');
 if (!existsSync(lib)) continue;
 const artifacts = readdirSync(lib).filter(file => /^client(?:\.[\w.-]+)?\.js$/.test(file));
 if (artifacts.length === 0) continue;
 const scripts = new Map();
 for (const file of artifacts) {
  const path = realpathSync(resolve(lib, file));
  if (seen.has(path)) continue;
  seen.add(path);
  const text = readFileSync(path, 'utf8');
  scripts.set(file, scriptRequests(file, text));
  asyncChunks += scripts.get(file).asyncChunks;
 }
 if (!scripts.size) continue;
 packages++;
 files += scripts.size;
 const entryChunks = new Set();
 for (const script of scripts.values()) if (script.registersEntry) for (const chunk of script.registeredChunks) entryChunks.add(chunk);
 for (const [file, script] of scripts) for (const imported of script.imports) {
  if (imported.specifier.startsWith('./') && !CLIENT_CHUNK_FILE.test(imported.specifier.slice(2))) {
   violations.push(name + '/' + file + ': invalid relative chunk ' + imported.specifier);
   continue;
  }
  if (resolutionCandidates(resolve(lib, imported.specifier)).some(path => existsSync(path))) continue;
  if (imported.factoryRequire && isEntryCarriedChunk(imported.specifier, entryChunks)) continue;
  violations.push(name + '/' + file + ':' + imported.line + ': unavailable chunk ' + imported.specifier);
 }
}
assert(files > 0, 'No packaged client artifacts were checked');
assert.deepEqual(violations, [], 'Packaged client artifacts cannot be loaded by the browser module system');
console.log(JSON.stringify({ passed: true, packages, files, asyncChunks }));

function isEntryCarriedChunk(specifier, entryChunks) {
    const chunk = specifier.slice('./'.length);
    return specifier.startsWith('./') && CLIENT_CHUNK_FILE.test(chunk) && entryChunks?.has(chunk) === true;
}
/** Paths a relative JavaScript module request can resolve to in a published package. */
function resolutionCandidates(target) {
    const base = target.replace(/\/+$/, '');
    return [
        target,
        ...['.js', '.mjs', '.cjs', '/index.js', '/index.mjs', '/index.cjs'].map(suffix => base + suffix),
    ];
}
/**
 * Extract relative static imports, re-exports, dynamic imports, and requires, and the Client module factories the
 * script registers through `__ModuleLoader__.load({ id, chunk?, factory, provides? })`.
 */
function scriptRequests(file, sourceText) {
    const source = ts.createSourceFile(file, sourceText, ts.ScriptTarget.Latest, false, ts.ScriptKind.JS);
    const requests = { imports: [], registersEntry: false, registeredChunks: [], asyncChunks: 0 };
    const record = (node, literal, factoryRequire) => {
        if (literal === undefined || !ts.isStringLiteralLike(literal) || !literal.text.startsWith('.'))
            return;
        requests.imports.push({
            specifier: literal.text,
            line: source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1,
            factoryRequire,
        });
    };
    const register = (registration) => {
        const chunk = registration.properties.find((property) => ts.isPropertyAssignment(property) && ts.isIdentifier(property.name) && property.name.text === 'chunk');
        if (chunk === undefined)
            requests.registersEntry = true;
        else if (ts.isStringLiteralLike(chunk.initializer))
            requests.registeredChunks.push(chunk.initializer.text);
        const deps = registration.properties.find(property => ts.isPropertyAssignment(property) && ts.isIdentifier(property.name) && property.name.text === 'deps');
        if (deps && ts.isArrayLiteralExpression(deps.initializer))
            for (const dependency of deps.initializer.elements) record(dependency, dependency, true);
    };
    /** @param inFactory - Whether the node lies inside the `factory` or `provides` of a `__ModuleLoader__.load` registration. */
    const visit = (node, inFactory) => {
        if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) {
            record(node, node.moduleSpecifier, false);
        }
        else if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) {
            record(node, node.arguments[0], false);
        }
        else if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)
            && ts.isIdentifier(node.expression.expression) && node.expression.expression.text === 'require'
            && node.expression.name.text === 'async') {
            requests.asyncChunks++;
            record(node, node.arguments[0], inFactory);
            const options = node.arguments[1];
            if (options && ts.isObjectLiteralExpression(options)) {
                const deps = options.properties.find(property => ts.isPropertyAssignment(property) && ts.isIdentifier(property.name) && property.name.text === 'deps');
                if (deps && ts.isArrayLiteralExpression(deps.initializer))
                    for (const dependency of deps.initializer.elements) record(dependency, dependency, true);
            }
        }
        else if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === 'require') {
            record(node, node.arguments[0], inFactory);
        }
        else if (ts.isCallExpression(node) && isModuleLoaderLoad(node.expression)) {
            const registration = node.arguments[0];
            if (registration !== undefined && ts.isObjectLiteralExpression(registration)) {
                register(registration);
                for (const property of registration.properties)
                    visit(property, inFactory || isFactoryProperty(property));
                return;
            }
        }
        ts.forEachChild(node, (child) => { visit(child, inFactory); });
    };
    visit(source, false);
    return requests;
}
/** Whether a registration member is its `factory`, or its `provides`, whose functions receive the same `require`. */
function isFactoryProperty(property) {
    return (ts.isPropertyAssignment(property) || ts.isMethodDeclaration(property))
        && ts.isIdentifier(property.name) && (property.name.text === 'factory' || property.name.text === 'provides');
}
/** Whether a callee is `__ModuleLoader__.load`, directly or as a `window` property. */
function isModuleLoaderLoad(callee) {
    if (!ts.isPropertyAccessExpression(callee) || callee.name.text !== 'load')
        return false;
    const loader = callee.expression;
    if (ts.isIdentifier(loader))
        return loader.text === '__ModuleLoader__';
    return ts.isPropertyAccessExpression(loader) && loader.name.text === '__ModuleLoader__'
        && ts.isIdentifier(loader.expression) && loader.expression.text === 'window';
}
