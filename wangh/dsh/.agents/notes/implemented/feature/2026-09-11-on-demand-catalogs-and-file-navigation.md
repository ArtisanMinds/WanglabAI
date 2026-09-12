# Agent Note: On-demand catalogs and file navigation

Status: implemented

English | [中文](2026-09-11-on-demand-catalogs-and-file-navigation.zh.md)

## Problem

Opening model and subagent menus can trigger directory walks and cold Agent construction. File navigation needs outline, quotation, and change inspection without another resident plugin tree or repeated transcript scans.

## Decision

JSONL discovery reads real directory entries in batches of sixteen and settles each batch before reporting failures. Cold model reads use logged selection through the existing history reader. Preset discovery merges concurrent reads, preserves root precedence, and drops its result after settlement.

The conversation file panel adapts outline and quotation interactions from DSH-better-sidebar with its MIT notice preserved. Outline discovery runs when opened; text quotation appends to the current draft. File changes come from already-loaded native diff results and open the existing tool-details renderer. No filesystem watcher or extra history request is introduced.

The context popup keeps compression behind confirmation. Its before/after display uses the token-meter's constant-work projection of the last successful compaction, including checkpoint replay; no billing value is estimated or replaced.

## Alternatives considered

**A permanent discovery cache** needs another invalidation mechanism for user-authored presets. Sharing only the active read preserves visibility on the next lookup.

**Installing the complete sidebar plugin** adds its own navigation and file state. Adapting its interactions keeps authorization, previews, drafts, and tool details with their existing owners.

## Consequences

Directory work remains bounded and menu reads do not resume cold Agents. File changes cover loaded native diff results, not arbitrary shell writes or unloaded history. Preview references become model input only after the user sends the draft. Focused checks cover cold reads, persistence discovery, compression replay, outline navigation, quotation, and diff targets; these are functional checks, not concurrent-user load tests.
