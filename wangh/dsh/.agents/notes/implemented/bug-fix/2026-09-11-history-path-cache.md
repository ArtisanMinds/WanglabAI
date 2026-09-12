# Agent Note: History lookup without negative path growth

Status: implemented

English | [中文](2026-09-11-history-path-cache.zh.md)

## Context

A shared Worker held about 4,000 project directories during history import. Looking up each new session opened four nonexistent paths in every unrelated project. Container kernel memory reached 3.4–3.7 GiB while process memory stayed around 200–400 MiB, exhausting a 4 GiB limit and delaying conversation requests.

## Decision

Enumerate real project entries before probing a session artifact. Preserve duplicate-id, incompatible-encoding, legacy-layout and file-identity checks. Do not retain negative lookup results or add a second persistent index. Route migration with the same Worker selector as live requests and allow one in-flight import per Worker while the shared development service remains available.

Session listing accepts a selected identity set. WangH derives it from authenticated chat ownership; JSONL skips unrelated headers, and SQLite reuses indexed metadata lookup. Cold identity inspection and resume select one identity instead of listing the entire store.

## Alternatives considered

Increasing memory alone retains the growing lookup cost. A process-local path index requires invalidation for external writers. Dropping host caches would affect unrelated services. Directory enumeration removes the absent-path growth without either change.

## Verification

The JSONL and Zstandard suites cover actual persistence. A targeted regression checks zero artifact opens for a missing id and discovers a file added afterwards. Deployment observes container kernel memory, process memory and real historical conversation loading while importing.

## Consequences

Targeted discovery still enumerates project directories, but filesystem metadata grows with stored directories and files rather than every possible project/session pair. Log bytes, original chats, files and storage identity remain intact.
