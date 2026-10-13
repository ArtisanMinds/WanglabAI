# Executor file reads

Directory listings, document previews and model file tools use separate readers. The authenticated WebUI adapts native workspace listings and previews to the user's Executor. The model filesystem adapter uses the signed `/executor/v1/fs` capability; its selected root, permission mode and bundled-skill access remain enforced by the Executor.

`readText` without options returns the existing JSON content. Its optional `stream: true` response uses `application/octet-stream` for raw file bytes. The Executor resolves the signed path, opens a regular inode without following replacement symlinks and retains the descriptor until the response ends. Cancellation awaits an in-flight open and closes its descriptor. A disconnected response stops its file reader before closing the retained descriptor.

The model adapter's `streamText` decodes UTF-8 across chunks, preserves the original BOM and rejects NUL bytes or invalid UTF-8. Abort or an early iterator exit cancels unread response bytes. A retained older Executor ignores the optional flag and returns its existing `application/json` response, which the adapter still accepts. Unexpected successful response types fail instead of being interpreted as file text.

Native model text reads continue scanning through EOF to report the exact total line count. They use streaming at the existing 10 MiB threshold; smaller files retain whole-file reads. This transport change removes whole-file JSON buffering and parsing for streamed files without changing the tool's output or adding requests per chunk. The raw response requires a new Executor image; compatible existing user Executors keep their original JSON behavior until their next normal replacement.

Office conversion remains owned by Open Terminal. Its existing queue can wait 10 seconds before a conversion's 60-second process deadline. WebUI's preview request allows 90 seconds for those stages and cleanup; ordinary downloads retain their 60-second socket-read timeout. Preview transport failures use the native `document-render/failed` error with `timeout` or `unavailable` so the preview can settle visibly. This budget does not shorten the conversion itself.
