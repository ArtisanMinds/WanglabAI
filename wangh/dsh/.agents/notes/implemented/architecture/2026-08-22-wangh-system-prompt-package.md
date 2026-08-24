# Agent Note: WangH Owns the System-Prompt Package

Status: implemented

English | [Chinese](2026-08-22-wangh-system-prompt-package.zh.md)

## Problem

The system-prompt package is the authority that assembles WangH's model identity, persona, tool guidance, variables, and dynamic runtime context. Shipping that authority as `@deepseek-ai/dsh-system-prompt` incorrectly attributes WangH-owned model behavior to the upstream DSH product and leaves the deployment's most identity-sensitive package under a name that WangH does not own.

The package name appears throughout workspace manifests, source imports, Cordis compositions, generated snapshots, SDK fixtures, and the lockfile. Changing only the package manifest would leave those consumers resolving a missing package or silently retaining the old identity in derivative artifacts.

## Decision

The package at `packages/core/system-prompt/` is named `@wanglab-ai/wangh-system-prompt`. Every source import, workspace dependency, Cordis row, generated fixture, snapshot, and lockfile entry that resolves this package uses that exact name. Its fixed identity is `You are WangH, an AI working agent.` The durable context source retains the exact package id, while the browser projects that producer as `WangH`. The package remains the existing DSH system-prompt assembly service; its public TypeScript API, Cordis service name, event names, configuration fields, and on-disk paths do not change.

The old `@deepseek-ai/dsh-system-prompt` package name has no compatibility alias. A workspace installation creates only the WangH-scoped package link, and the WangH upstream patch records the rename so source synchronization reapplies it as one deployment-owned modification.

Other DSH packages retain their existing names. This rename identifies the package that owns WangH's model-facing system instructions without claiming unrelated upstream packages or changing provider protocol behavior.

## Alternatives considered

**Keep the upstream package name and patch only prompt text.** The runtime output would be WangH-specific while manifests, diagnostics, fixtures, and dependency graphs continued to attribute its owner to DeepSeek. That mismatch makes ownership unclear during updates and incident review.

**Rename every DSH package into the WangH scope.** Most packages still implement upstream-neutral runtime capabilities. A repository-wide rescope would create unnecessary patch churn and obscure which component contains WangH-owned model identity.

**Publish an alias for the old package name.** Two names for one Cordis service would add dependency and composition ambiguity. WangH builds the complete pre-release workspace and can update every consumer atomically, so an alias has no current consumer.

## Consequences

WangH has an explicit package-level owner and user-visible identity for model-facing system instruction assembly, while the package's runtime API and session event format remain unchanged. Upstream DSH refreshes must reapply the recorded rename, and newly added consumers must depend on the WangH-scoped name. External configurations that still name `@deepseek-ai/dsh-system-prompt` fail resolution instead of receiving a silent compatibility mapping.

## Testing

Workspace installation verifies that only the WangH-scoped link resolves. Package tests, GUI replay, type checking, and production builds exercise the renamed imports and Cordis compositions; the WangH upstream verifier checks that the recorded DSH patch reproduces the source tree.
