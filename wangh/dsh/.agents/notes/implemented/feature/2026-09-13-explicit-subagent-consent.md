# Agent Note: Explicit subagent consent

Status: implemented

English | [中文](2026-09-13-explicit-subagent-consent.zh.md)

## Problem

Automatic delegation can create additional charged model requests without the user choosing parallel work. Hiding a tool alone does not control direct service calls or descendants.

## Decision

The [gateway](../../../../packages/host/apiproxy/README.md) defaults delegation off in every mode. Its existing tool selection records explicit consent separately from legacy automatically enabled selections. The [composer](../../../../packages/client/ui-conversation/README.md) exposes one switch before Goal and Market using the existing menu control.

The [subagent service](../../../../packages/subagent/subagent/README.md) authorizes one-shot starts, continuable starts, and follow-up through a serial event. The gateway checks the current root conversation's consent, including requests from descendants. Inspection and interruption remain available; disabling startup does not cancel already admitted work.

## Alternatives considered

UI-only filtering does not enforce lower-level calls. Removing the providers globally prevents individual conversations from opting in. Reusing legacy tool names as consent would silently enable historical conversations.

## Consequences

Delegated workflows share the switch. Ordinary file, shell, search, goal, and job tools retain their mode defaults. Focused checks cover legacy resume, custom modes, direct dispatch denial, descendant authorization, persistence, and toggling both ways.
