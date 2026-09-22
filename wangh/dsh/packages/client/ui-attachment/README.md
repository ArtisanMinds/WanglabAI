# @deepseek-ai/dsh-client-ui-attachment

English | [中文](README.zh.md)

Dynamic attachment presentation plugin for the conversation UI. It waits for the conversation package's `conversation.input.attachments` and `conversation.message.images` declarations through `ctx.slots.inject`, then registers the composer attachment rail, conversation drop target, chat-history image gallery, and original-image lightbox. The conversation slot owner supplies attachment data, image loading, preview and detach callbacks, and its namespace translator; presentation components remain pure props and are not exported from the package entry.

## Attachment rail

`AttachmentRail` renders pending draft images as fixed 64px thumbnails (16px radius) and uploaded files as 64px-high cards (8px radius), capped at 240px or the rail width. File cards show the shared file-category icon, an ellipsized filename, and a localized extensionless label or uppercase extension. Their preview callback opens the conversation's Workspace viewer; their always-visible detach control removes only the draft reference, never uploaded bytes. Admission locks detach while previews remain usable. Image thumbnails retain their original-image preview and hover/focus remove control; coarse-pointer surfaces keep that control visible. The [composer file-card decision](../../../.agents/notes/implemented/feature/2026-09-08-composer-file-cards.md) owns reference persistence and serialization.

The rail uses one horizontally scrolling row whose scrollbar stays hidden. Circular edge arrows page one viewport, minus 64px of context and floored at 200px, with smooth scrolling or instant motion under `prefers-reduced-motion: reduce`. Scroll, item-count changes, and a ResizeObserver update arrow visibility, including sidebar and panel resizing. A non-passive wheel listener consumes vertical deltas, converts them to horizontal movement capped at 60px, and preserves diagonal horizontal intent; purely horizontal pans remain native. New attachments reveal the rail's end, removal retains its position, and mounting an existing draft starts at the beginning. The owner renders the rail only while attachments exist.

## Message images and the lightbox

`MessageImage` renders one durable history image, loading a session-authorized URL through the owner's `ImageLoader`; a failed load renders an explicit retry control, and a settled load answers a single click by opening `ImageLightbox` (clicks during loading are ignored). Sizing follows DeepSeek Chat: a message's lone image (`variant="single"`) renders at 240px on its longer edge with the displayed aspect ratio clamped to [0.25, 4] — the overflow is cropped by `object-fit: cover`, anchored to the top of very tall images and the left of very wide ones — and never upscales past its natural size; an image among several (`variant="tile"`) is a fixed 64px square. `ImageGallery` wraps a message's images in one aligned wrapping flex group (`end` for user messages, `start` for assistant messages), picks the variant from the image count, and renders nothing for an empty list. `ImageLightbox` is a document-level modal preview over the shared dialog mask (`--dsw-alias-bg-mask-1` + `--dsw-mask-blur`, painted on its own layer so the blur never touches the previewed image) that closes on Escape, a mask press, or its close control, and restores focus to its opener on unmount.

## Drop overlay

`DropOverlay` fills the positioned conversation drop region with its illustration, title, and accepted-drop limits. Composer listeners attach to the nearest `data-conversation-drop-target` and ignore claimed events and Workspace panels. The pointer-inert overlay uses an absolute portal. Returning an OS drag to the desktop clears it without dropping or uploading: document exit, Escape, blur, pointer return, and a one-second expiry without drag events all release state. In-page `dragend` is not required. Workspace uploads remain available beside it and never become composer attachments. The [embedded conversation state decision](../../../.agents/notes/implemented/bug-fix/2026-09-12-embedded-conversation-state.md) owns routing and cancellation.

Pasted-text cards retain the standard 64px height. Their shared hover preview shows the excerpt, line count, full-file preview link, and Paste as text action supplied by the composer owner. The preview prefers the space above the card and remains reachable across the pointer gap; focus and touch activation also expose its actions. The remove control stays separate from the preview. Presentation metadata does not retain the entire text, and opening a hover preview makes no file request. Byte progress and individual retries belong to the [conversation upload queue](../ui-conversation/README.md).

## Model Experience

None, as the plugin only renders attachment state supplied by the conversation UI and contributes no model-visible input.

#### KV Cache effect

None; this package neither assembles nor sends a provider request.

## Known Limitations and Deferred Work

- **No zoom or download in the lightbox** — the preview renders the original at fit-to-viewport size only.
- **The lightbox does not trap focus** — it sets `aria-modal` and restores focus on close, but Tab can reach the page behind it.
