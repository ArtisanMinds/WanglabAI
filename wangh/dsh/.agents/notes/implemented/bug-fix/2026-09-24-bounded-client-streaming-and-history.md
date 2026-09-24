# Agent Note: Bounded client streaming and turn-aligned history

Status: implemented

English | [中文](2026-09-24-bounded-client-streaming-and-history.zh.md)

## Problem

Long conversations combine tooltip layout, frequent nested Tool updates, paged history, and cancellation. Unnecessary layout reads and object replacement amplify rendering work. A cancelled stream can retain queued frames; a completed remote command can retain its abort listener. Message-count pagination can split a Turn even when a small extension would include its beginning.

## Decision

WangH selectively adapts upstream DSH fixes while retaining its HTTP/WebSocket carrier and session persistence. The upstream duplex gateway and online plugin manager are not present in this vendored version.

The [Tooltip](../../../../packages/client/ui-primitives/src/Tooltip.tsx) adapts upstream [observed sizing](https://github.com/deepseek-ai/deepseek-harness/commit/c92d5ebe18): it reads the anchor when opened and fits the hidden bubble when `ResizeObserver` delivers its size. WangH's side placement, viewport clamping, owner-document portal, and dismissal remain. Nested hints suppress their ancestors. The shared jsdom observer fixture also comes from upstream; geometry tests supply controlled observations.

The [Tool Definition](../../../../packages/client/ui-conversation/src/client/conversation-nodes/tool.ts) adapts upstream [batched publication](https://github.com/deepseek-ai/deepseek-harness/commit/b2817d77fb). Code Dispatch updates accumulate at frame cadence; root calls and final results publish immediately. Unchanged projections retain their identity.

The [history API](../../../../packages/host/apiproxy/README.md) and [client runtime](../../../../packages/client/runtime/README.md) adapt upstream [Turn windows](https://github.com/deepseek-ai/deepseek-harness/commit/50ba2c8bb2). Both ordinary and subagent transcripts request at least 50 messages and two Turns, bounded by 500 messages or available history. Message provenance remains contiguous, a long single Turn may cross pages at the hard limit, and reconnect invalidates outstanding page replies. Binary search locates an earlier sequence boundary without copying the whole log.

Upstream [cancellation retention](https://github.com/deepseek-ai/deepseek-harness/commit/4cfd292a7b) concerns a duplex implementation that reuses unresolved cancellation promises. WangH's [browser carrier](../../../../packages/client/connection/README.md) and Host queue already keep one waiter per stream. Cancellation clears their delivery buffers and releases the waiter and listeners; ordinary closure still drains received frames. Durable events and Agent execution are independent of cancelling a transport subscription.

Upstream [bounded plugin installation](https://github.com/deepseek-ai/deepseek-harness/commit/ccaa0dc11c) concerns an online plugin manager. WangH's CLI uses inherited interactive stdio, which upstream also exempts from silent-output timeouts. Existing subprocess providers own process-tree termination. The deployed [remote executor adapter](../../../../../runtime/wanglab-executor-subprocess.mjs) additionally removes each command's abort listener when its completion promise settles, including failure and cancellation.

The [Markdown parser](../../../../packages/client/ui-primitives/src/markdown/parse.ts) marks a closed `math` code fence in the existing parse pass. Its renderer can typeset that block before the reply ends, without rewriting source offsets. The memoized native KaTeX DOM, MathML, `mhchem`, safe command policy, transparent background, and overflow styling remain the single formula renderer.

## Alternatives considered

**Upgrade the entire DSH tree.** The new gateway, session controller, and plugin manager introduce different transport and lifecycle contracts. These targeted fixes do not require replacing WangH's authorization, billing, and persistence integration.

**Copy a second Markdown renderer or normalize the whole source before parsing.** The OpenWebUI and DEEIX references offer useful rendering patterns, but a second renderer duplicates work, while source rewriting can invalidate code-edit offsets. KaTeX and parser-confirmed completion cover the observed display delay.

**Keep pages fixed at 50 messages.** That minimizes the initial payload but can orphan a Turn's beginning. A hard 500-message ceiling bounds the larger page while retaining complete Turns whenever possible.

## Consequences

Tool bursts cause fewer publications and tooltip sizing avoids a write-then-layout-read cycle. History pages can be larger than before; the upper bound still permits an unusually large Turn to span pages. Cancellation drops transient delivery frames, so reconnect must replay authoritative history. Subprocess cleanup retains the existing process ownership rules and adds no timeout to an interactive installation.

## Verification

Focused suites cover observed tooltip fitting, nested dismissal, batched child calls, contiguous and capped pages, reconnect races, buffer cancellation, listener disposal, and streaming math fences. The subprocess suites exercise process-tree cleanup; the remote executor tests exercise repeated successful commands, spawn failure, and cancellation. Keyless browser replay uses the assembled client to verify formula output and history loading. Existing unrelated GUI snapshot differences remain separately visible in the regression report.
