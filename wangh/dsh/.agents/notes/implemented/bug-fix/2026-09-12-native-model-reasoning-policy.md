# Agent Note: Native model reasoning policy

Status: implemented

English | [中文](2026-09-12-native-model-reasoning-policy.zh.md)

## Problem

Administrator aliases can hide the model family from native serializers. A gateway can also restrict an upstream model's thinking levels: the production Gemini Flash channel rejects MINIMAL even though the installed catalog offers it. Showing one level while dispatching another breaks the model selector's promise and can discard native thought signatures in later turns.

## Decision

The [Pi adapter](../../../../packages/llm/llm-pi-ai/README.md) keeps the administrator ID for selection and durable replay, inherits capabilities through `catalogModelId`, and serializes requests through optional `requestModelId`. The host relay authorizes that native ID only for the bound run's selected model. History already admitted for the same route and selected model uses the native ID during serialization, preserving provider thought signatures without allowing foreign history to impersonate that model.

Channel restrictions use the existing [per-model reasoning declarations](../feature/2026-08-08-pi-ai-per-model-reasoning-declarations.md), shared by directory and request profiles. Other models inherit the installed Pi catalog. An omitted effort selects the configured profile default or the lowest active supported level; the selector reports the same value. Google metadata calls select a supported active level because disabling thinking can itself require an unsupported native level.

GPT-6 Sol has an explicit fallback catalog entry from its official specification until the pinned Pi catalog supplies one. Both selection and dispatch receive the same native model identity and effort map; Off serializes as `none`. Administrator capacity overrides remain authoritative. This avoids disguising Sol as another model or assigning reasoning from its name alone.

## Alternatives considered

**Rewrite only the outgoing JSON.** The provider serializer has already selected its model-family behavior by then, and the picker would still advertise unsupported efforts. Native IDs and capability declarations must reach the adapter before serialization.

**Apply one Gemini effort map globally.** Pro, Flash, and budget-based models have different accepted settings. A channel-specific declaration preserves the upstream defaults for unaffected models.

## Verification

Focused tests exercise configured levels in directory and run profiles, native Gemini requests, omitted-effort defaults, authorized native IDs, and same-model thought-signature replay. Provider behavior outside the configured channel remains governed by the installed Pi catalog.

GPT-6 Sol tests capture all six effort values and function tools through the native Responses serializer. New API connectivity checks returned successful text and function-call responses for `none` and `low`; the upstream response labelled the `none` text request as `medium` while reporting zero reasoning tokens, so request acceptance does not establish that provider's internal effort handling.

## Consequences

The UI and provider request share one declared capability set, while administrator naming and authorization remain stable. The existing catalog and reasoning notes retain their independent rationale. Operators must update a channel declaration when that channel changes its accepted levels; this integration does not probe providers for capabilities.
