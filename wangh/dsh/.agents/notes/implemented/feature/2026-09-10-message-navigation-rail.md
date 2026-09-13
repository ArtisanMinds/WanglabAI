# Agent Note: Message navigation rail

Status: implemented

English | [中文](2026-09-10-message-navigation-rail.zh.md)

## Problem

Long conversations need a compact way to revisit a user message without repeatedly scrolling the transcript. A separate full-history navigator would add requests and maintain another view of the same history during streaming.

## Decision

The [conversation package](../../../../packages/client/ui-conversation/README.md) renders at most 50 sampled ticks for loaded user and steering messages, including the first, current, and last message. The integration adapts wx-yss's MIT-licensed `dsh-message-rail` plugin and the embedding application's compact ruler. The package preserves the license in `LICENSE.message-rail`.

Each visible tick reads its message through the existing keyed session selector. Hover and keyboard focus preview the question and last reply, using the existing turn index for the reply. Activation or dragging uses ChatView's scrollport and anchor helpers, releases bottom following, saves the reading position, and briefly highlights the target. The rail has no paging arrow or scrollbar. Upward scrolling within 128px of the loaded history's beginning invokes the transcript's anchored paging operation once until that request settles. Mounting, downward scrolling, and an exhausted history do not fetch a page. Touch preserves native vertical panning.

Geometry is measured after mount and on batched resize events. An IntersectionObserver tracks the reading line; text streaming and scrolling do not rescan message layout. New or removed rows update the observed set. The rail stays in the message gutter above the composer. Tick spacing uses 60% of the available height divided by 49, so shorter conversations form a centered cluster. Bars are 6.5px wide and 2px thick with pill ends; hover scales neighboring widths by 5, 4, 3, 2, and 1. Only the hovered tick, or the current reading tick at rest, uses the active color. Turns without a reply are muted. The 240px translucent preview fits the visible conversation bounds and is hidden on mobile or coarse pointers.

Sidebar dragging marks the document with `data-sidebar-resizing`. The embedding retains the iframe's initial width so long transcripts do not reflow on each pointer move. The rail pauses geometry and reading observers, while ChatView retains the current reading anchor. Pointer release, cancellation, blur, and teardown clear the resize state and restore responsive measurements. Code-toolbar blur also stays disabled during the drag. Message content and tick styling remain unchanged.

## Alternatives considered

**Mount the complete upstream plugin.** Its separate history index and paging path duplicate the native session window and add loading work. The integration retains the useful navigation behavior while reusing the existing session and paging ownership.

**Render a button for every message.** Long sessions would grow the navigation DOM and overflow the compact ruler. Sampling bounds that work while retaining the current reading position and both ends.

## Verification

Component checks cover bounded rendering with 200 messages, text preview, target activation and highlight expiry, upward paging with busy and end guards, a single message on narrow screens, and panel resizing with bounded previews. Existing ChatView tests cover anchored paging and scroll following. Browser verification covers the assembled presentation.

## Consequences

The rail adds navigation within loaded history without changing session logs, provider requests, model context, or KV caching. Messages outside that window become navigable after earlier-history paging. When no gutter space remains, ordinary transcript scrolling remains available.
