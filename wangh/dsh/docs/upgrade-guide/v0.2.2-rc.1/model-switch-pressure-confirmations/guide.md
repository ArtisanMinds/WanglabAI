---
kind: upgrade-guide
description: "Automatic model-switch compaction now follows the configured consecutive pressure confirmations."
---

# Model switches follow pressure confirmations

English | [中文](guide.zh.md)

## Change

Automatic compaction previously bypassed `pressureConfirmations` after a provider/model switch. It now requires the configured number of consecutive above-threshold steps on the destination route, defaulting to three. Pre-step checks, request checks, and retries within one step count once. A route change resets confirmation progress. Provider-confirmed context overflow retains its independent compaction and retry path.

## Migration

1. Keep the default configuration to require three pressure confirmations, including after switching models. Requests may proceed before confirmation completes.
2. Deployments that require immediate pressure compaction can explicitly set `pressureConfirmations: 1` on their `@deepseek-ai/dsh-compaction-basic` row in `cordis.patch.yml`.
3. Verify that an isolated high-usage response does not trigger automatic compaction and that sustained pressure triggers it only after the configured number of distinct steps.
