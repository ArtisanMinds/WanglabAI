# Agent Note: Historical conversation loading and reference isolation

Status: implemented

English | [中文](2026-09-23-history-loading-and-reference-isolation.zh.md)

## Problem

Shared workers retain thousands of project directories. Ordinary conversation lookups discarded discovered paths, so revision checks and cold history inspection repeated archive-wide directory scans. Unquoted `@` completion also queried the standalone session-reference catalog; searching titles read unrelated transcripts and accumulated obsolete requests, delaying normal history reads.

## Decision

The JSONL backend retains physical locations after successful discovery or materialization for both ordinary and child sessions. Known selected listings and inspections validate the target directly. A missing artifact evicts its location and triggers discovery; unknown misses are not cached. Complete metadata discovery still detects duplicates and refreshes the location map. The existing parent index and its ownership rules remain separate.

WangH's browser source requests only file-reference candidates. Its authenticated proxy checks the remote agent ID for file and session-reference requests, and returns an empty session-candidate result without contacting a worker, including for older browsers. The shared-worker patch disables automatic cross-session context preparation. Standalone DSH retains its combined file/session source. Historical-chat opening has a 30-second deadline, after which the existing retry interface replaces loading.

## Alternatives considered

Restarting workers removes accumulated queries temporarily. Caching only the candidate response leaves cross-user discovery and other repeated root lookups intact. A persistent index introduces another recovery format; a process-local location map reuses the single-writer policy and existing artifact validation.

## Consequences

Conversation bodies, billing receipts, and branch history remain authoritative in their existing stores. Location memory is proportional to discovered IDs and paths. New duplicate artifacts added outside the owner are discovered by a complete listing or remount; missing cached paths and unknown IDs rediscover on demand. Regression checks cover restored ordinary histories, selected reads without unrelated directory enumeration, moved and deleted artifacts, duplicate detection, file-reference ownership, embedded completion, and cancelled opening requests.
