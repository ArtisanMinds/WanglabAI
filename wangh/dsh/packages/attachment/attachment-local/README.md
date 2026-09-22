# @deepseek-ai/dsh-attachment-local

English | [中文](README.zh.md)

The private local implementation of [`@deepseek-ai/dsh-attachment`](../attachment). Objects land at `<DSH_HOME>/attachments/v1/objects/<sha256-prefix>/<sha256>` and are addressed by an opaque `sha256:` id. Each process proves a home durable once by syncing every ancestor entry to the filesystem root, so a directory another process created but has not yet synced is never mistaken for a safe boundary. Writes then use a private staging directory, owner-only files, a synced temporary file, an atomic exclusive hard-link publish, and directory syncs on the publication path (POSIX; Windows relies on filesystem metadata journaling) so the reported reference survives a crash. Admission fully decodes the raster; reads verify the digest and probe the logged metadata without decoding the raster again. Source admission defaults to 8192px per side, 40 million pixels and 10 MiB per image. A later policy reduction does not make already-admitted history unreadable.

`DSH_HOME` resolves through the shared path policy: explicit config, `$DSH_HOME`, then `~/.dsh`. Session logs contain only the reference and verified metadata, never this host path. `readImage` forwards optional cancellation into the filesystem read, observes it around verification, and preserves it instead of wrapping it as `ATTACHMENT_READ_FAILED`.

## Model Experience

`readImageRequest` leaves original storage, preview and download bytes unchanged. It caches aspect-preserving, EXIF-oriented sRGB copies below `request-images/`, keyed by the original reference, encoder version and resolved limits. `requestImageMaxDimension` defaults to 2000px and `requestImageMaxBytes` to 3.5 MiB. A copy also cannot exceed its original encoded size, preserving conservative request-wide image accounting. Compliant originals pass through. Resizing first tries lossless PNG, then JPEG or alpha-preserving WebP at qualities 85, 75 and 60; inability to fit returns `IMAGE_TOO_LARGE` before inference. Missing or invalid cache entries regenerate. These local encoding attempts do not issue model calls or retry an entire conversation run.

Indirectly, through durable replay of historical user images and structured model image output after restart and fork.

#### KV Cache effect

None beyond the image block owned by the requesting adapter.

## Known Limitations and Deferred Work

- Objects are retained indefinitely; reference-aware garbage collection is deferred.
- The local backend assumes the host and provider adapter share this filesystem service.
- Animated GIF metadata is validated from the logical screen; frame-level decoding policy is provider-owned.
