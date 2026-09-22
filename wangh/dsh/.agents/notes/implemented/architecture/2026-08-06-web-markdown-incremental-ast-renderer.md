# Agent Note: Incremental streaming markdown through a direct mdast renderer

Status: implemented

English | [中文](2026-08-06-web-markdown-incremental-ast-renderer.zh.md)

## Problem

`MarkdownText` re-parsed the whole accumulated reply on every streaming publish: react-markdown's string-only API builds a fresh unified processor per render and runs micromark → mdast → hast → React over the full text, so per-chunk main-thread work grew linearly with the reply and the stream's cumulative cost grew quadratically. The existing mitigations (frame batching, the isolated streaming tail, the plain fence arm) bounded how often and how widely that work ran, never how much text each run re-parsed. Fixing it needs AST-level input — freezing settled blocks and re-parsing only the source tail — which the string-only wrapper structurally cannot express.

## Decision

`MarkdownText` renders mdast directly and parses incrementally while streaming:

- **Grammars** ([parse.ts](../../../../packages/client/ui-primitives/src/markdown/parse.ts)): streaming and settled rendering share `parseGfmWithMath`; `extractMarkdownPlainText` uses the math-free `parseGfm` to retain TeX source in labels. Shared micromark extensions define the block boundaries. Math nodes retain original source and parser-confirmed closing fences, so unfinished display blocks stay intact across blank lines and cannot freeze as unrelated Markdown.
- **Incremental parsing** ([incremental.ts](../../../../packages/client/ui-primitives/src/markdown/incremental.ts)): CommonMark block parsing is line-based, so appended text reshapes only the parse frontier. `IncrementalMarkdownParser` keeps the trailing two blocks unstable (the last block is the frontier; the second-to-last is safety margin), freezes everything before them, and re-parses only the source tail from the last frozen block's `position.end.offset` — the parser's own offsets, no bespoke source scanning. Each source region parses O(1) times per stream instead of once per chunk; a single giant block (an unclosed fence) degrades to the old full-reparse cost and no worse. Non-append input resets the state under a bumped generation.
- **Rendering** ([render.tsx](../../../../packages/client/ui-primitives/src/markdown/render.tsx), [katex.tsx](../../../../packages/client/ui-primitives/src/markdown/katex.tsx)): one switch maps mdast nodes to semantic React elements. Frozen blocks retain source-offset keys and cached elements. Memoized formula components typeset complete TeX, including chemistry, and retain the generated markup across unrelated stream updates. Only KaTeX output produced with trusted commands disabled enters the browser HTML parser; native MathML and SVG namespaces remain intact. Incomplete or unsupported formulas render their original source as React text.

Representative DOM is pinned by `tests/fixtures/markdown-dom`. Intentional formatting changes update the affected fixtures; refactors preserve them. `tests/markdown-incremental.client.spec.tsx` checks fresh-render equivalence at appended prefixes, frozen DOM identity, and reset behavior. `tests/markdown-math.client.spec.tsx` covers complete and incomplete formulas, chemistry, TeX environments, native namespaces, inert HTML, and reuse of unchanged formula markup.

This reverses the [assistant-markdown note](../feature/2026-07-23-web-assistant-markdown.md)'s rejected alternative ("maintain a custom React walker"): the incremental requirement is new evidence, the walker's security-sensitive branches (URL allowlist, image policy, inert HTML) were already product-owned functions, and the dependency no longer deleted owned code — it blocked the architecture. That note's untrusted-output policy and renderer selection are unchanged.

## Alternatives considered

**Keep react-markdown and split the source into per-segment `<ReactMarkdown>` instances.** Zero renderer ownership, but each frame parses the tail twice (boundary detection + render), settled math still re-parses everything, hast construction and the per-render processor remain, and blocks remount when crossing the freeze boundary because element trees cannot be cached across instances.

**Render cached mdast through `mdast-util-to-hast` + `hast-util-to-jsx-runtime`.** Keeps upstream's node mappings for free, but retains the hast intermediate per frame and two new direct dependencies for a pipeline whose mapping surface is small, closed, and now pinned by fixtures.

**Parse KaTeX output with `hast-util-from-html-isomorphic` (as rehype-katex does).** A parse5-based parser and another React tree add work for markup that KaTeX already generates with trusted commands disabled. Native HTML parsing preserves its MathML and SVG nodes without an additional parser dependency.

## Consequences

Streaming parsing tracks the unstable tail, while unchanged formulas retain their typesetting and DOM. The package owns the Markdown node mappings and a small KaTeX wrapper, with focused fixtures covering the generated output. Reference-style links and footnotes whose definitions cross a freeze boundary can remain literal during streaming; the settled full parse resolves them. Translucent code surfaces remain owned by their existing theme tokens and toolbar styles.
