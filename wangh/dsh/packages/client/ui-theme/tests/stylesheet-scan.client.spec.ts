/** Tests for the package-tree scan helpers that the stylesheet contracts range over. */
/** Tests for the package-tree scan helpers that the stylesheet contracts range over. */
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import ts from 'typescript'
import { afterEach, expect, it } from 'vitest'
import { packageFiles, parseRules } from './stylesheet-scan.ts'

const roots: string[] = []

afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true })
})

it('skips dot directories holding transient roots', () => {
  const root = mkdtempSync(join(tmpdir(), 'dsh-stylesheet-scan-'))
  roots.push(root)
  mkdirSync(join(root, 'pkg', 'nested'), { recursive: true })
  writeFileSync(join(root, 'pkg', 'package.json'), '{}')
  writeFileSync(join(root, 'pkg', 'nested', 'package.json'), '{}')
  mkdirSync(join(root, '.typert-worker-failure-probe'))
  writeFileSync(join(root, '.typert-worker-failure-probe', 'package.json'), '{}')

  // The helper reports `/`-separated paths on every platform, so the Windows
  // temporary root's separators must not reach the expectation. Traversal
  // reports the nested manifest before its parent, and directory order is not
  // guaranteed, so both sides are compared sorted.
  const normalized = root.replaceAll('\\', '/')
  expect(packageFiles(name => name === 'package.json', root).sort()).toEqual([
    `${normalized}/pkg/nested/package.json`,
    `${normalized}/pkg/package.json`,
  ])
})

it('keeps component CSS module references synchronized with their stylesheets', () => {
  const root = fileURLToPath(new URL('../../', import.meta.url))
  const missing: string[] = []
  for (const file of packageFiles(name => name.endsWith('.tsx'), root).filter(file => file.includes('/src/'))) {
    const ast = ts.createSourceFile(file, readFileSync(file, 'utf8'), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
    const modules = new Map<string, Set<string>>()
    for (const statement of ast.statements) {
      if (!ts.isImportDeclaration(statement) || !ts.isStringLiteral(statement.moduleSpecifier)
        || !statement.moduleSpecifier.text.endsWith('.module.css') || statement.importClause?.name === undefined) continue
      const css = readFileSync(resolve(dirname(file), statement.moduleSpecifier.text), 'utf8')
      modules.set(statement.importClause.name.text, new Set(parseRules(css).flatMap(rule => rule.selectors.flatMap(
        selector => [...selector.matchAll(/\.([\w-]+)/g)].map(match => match[1]!),
      ))))
    }
    const visit = (node: ts.Node): void => {
      if (ts.isPropertyAccessExpression(node) && ts.isIdentifier(node.expression)) {
        const classes = modules.get(node.expression.text)
        if (classes !== undefined && !classes.has(node.name.text)) {
          missing.push(`${relative(root, file)}: ${node.expression.text}.${node.name.text}`)
        }
      }
      ts.forEachChild(node, visit)
    }
    visit(ast)
  }
  expect(missing).toEqual([])
})
