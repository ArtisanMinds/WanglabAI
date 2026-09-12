# Agent Note: Parent-indexed subagent listing

Status: implemented

English | [中文](2026-09-11-parent-indexed-subagent-listing.zh.md)

## Problem

Shared WanglabAI workers retain ordinary conversations alongside subagents. Enumerating every stored header for each child menu makes lookup cost grow with unrelated history. Cold child inspection also searches every project when its physical location is discarded.

## Decision

Persistence exposes batched `listByParent()` queries, with metadata-list filtering as the default backend implementation. The deployed JSONL backend builds a process-local parent index from one shared initial scan and adds headers after successful materialization. Indexed locations serve subsequent child inspection and revision checks. Selected artifacts are revalidated, absent files are removed, and callers receive detached headers. A full unfiltered listing refreshes the index; concurrent materialization prevents an older scan from replacing newer entries.

Direct subagent listing queries the parent and one additional child level for `hasChildren`. Descendant listing walks only reachable parents, preserving ordinary traversal nodes, live-header precedence, cycle protection, ordering, and projection-owned classification.

## Alternatives considered

A persistent sidecar index requires another crash-consistency and backup protocol. The deployment has ample RAM and one owner per worker root, so a rebuildable memory index keeps the existing log format. Directory watchers add registrations across the complete archive; repeated polling brings back unrelated-history work.

## Consequences

First access after a restart still reads stored metadata once. Out-of-band file additions or moves require a complete metadata refresh or backend remount; application writes update the index directly. Removed indexed artifacts disappear on lookup. Other backends retain the default unindexed implementation. Initial cancellation waits for the shared scan to settle and does not cancel other readers. Focused real-JSONL checks cover directory-read counts, cold inspection, incremental publication, deletion, refresh, remount, failure retry, cancellation, and subagent-tree semantics; transcript contents are unchanged.
