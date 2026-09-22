# Agent Note: Explicit subagent consent

Status: implemented

English | [中文](2026-09-13-explicit-subagent-consent.zh.md)

## Problem

Automatic delegation can create additional charged model requests without the user choosing parallel work. Hiding a tool alone does not control direct service calls or descendants.

## Decision

The [gateway](../../../../packages/host/apiproxy/README.md) defaults delegation off in every mode. Its existing tool selection records explicit consent separately from legacy automatically enabled selections. The [composer](../../../../packages/client/ui-conversation/README.md) exposes independent Subagents and Workflows switches before Goal and Market using the existing menu control. The selected tool names distinguish both capabilities; the existing delegation authorization remains true while either group is selected.

Market's manual checks are explicit user choices saved as per-user new-conversation defaults. They reuse the host checkbox, update immediately, and show save status. Each response updates only its own choice so concurrent requests cannot overwrite newer choices; failure restores that choice. Account changes cancel pending reads and responses. The embedding applies defaults only after a confirmed fresh creation or an explicit mode selection, keeping required tools. A retry or cold resume cannot re-enable delegation from a changed default. Untouched defaults require no additional tool-catalog requests. Saving a default neither starts work nor creates an ongoing goal.

The [subagent service](../../../../packages/subagent/subagent/README.md) authorizes one-shot starts, continuable starts, and follow-up through a serial event. The gateway checks the current root conversation's consent, including requests from descendants. Inspection and interruption remain available; disabling startup does not cancel already admitted work.

## Alternatives considered

UI-only filtering does not enforce lower-level calls. Removing the providers globally prevents individual conversations from opting in. Reusing legacy tool names as consent would silently enable historical conversations.

## Consequences

Turning off one delegation group preserves the other's selection. Ordinary file, shell, search, and job tools retain their mode defaults; goal creation is optional while inspection and updates remain available in Work. Focused checks cover independent switches, required tools, per-user defaults, fresh creation versus retry and cold resume, direct dispatch denial, descendant authorization, and persistence. Full browser interaction and paid provider tests are outside these lightweight checks.
