# Agent Note: Anonymous fetch HTTPS upgrades

Status: implemented

English | [中文](2026-09-12-anonymous-fetch-https-upgrade.zh.md)

## Problem

Public websites commonly redirect their default HTTP address to HTTPS on the same host. Treating that transport upgrade as an unrelated origin causes a failed fetch for an otherwise available page.

## Decision

The [anonymous HTTP fetch provider](../../../../packages/web/web-fetch-http/README.md) accepts same-origin redirects and default-port HTTP-to-HTTPS upgrades on the same hostname. Every hop remains subject to URL validation, the redirect count, timeout, and response limits. Credential-bearing providers continue rejecting all redirects.

## Alternatives considered

**Retry only through another model call.** This preserves the original origin restriction but adds a failed tool result and latency for a routine transport upgrade.

**Follow every HTTP redirect.** This also permits unrelated hosts, non-default ports, and HTTPS downgrades. Those destinations still require an explicit request.

## Consequences

Anonymous public fetches can complete ordinary HTTPS upgrades in one tool call. This does not introduce SSRF protection or authorize forwarding credentials. Focused transport tests cover the successful upgrade and prove rejected targets are never contacted.
