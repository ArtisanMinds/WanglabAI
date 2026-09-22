# WangH OpenTerminal integration

This directory contains the OpenTerminal executor used by WangH. The HTTP API requires the executor's API key; WangH resolves the authenticated user and chat before forwarding requests.

## Process and terminal ownership

Background processes and browser PTYs retain their `X-User-Id` and `X-Session-Id` owners. Listing, reading, writing, killing, and WebSocket attachment require the same identifiers. Private per-user executors omit `X-User-Id` consistently on HTTP and WebSocket requests; `X-Session-Id` still separates conversations sharing project files. Recreating a live PTY identifier returns 409 instead of replacing its process. Model subprocesses and browser terminals retain their separate lifecycle APIs.

## File comparison

The internal `POST /files/compare` operation accepts `original`, `revised`, optional `root`, and `ignore_whitespace`. WangH supplies the authorized workspace root and checks both paths before provisioning an executor. OpenTerminal checks filesystem permissions and real paths again, including symbolic-link escapes. The operation reads files and never rewrites them.

Comparison reuses [upstream OpenTerminal's implementation](../../subproject/open-terminal/open_terminal/utils/file_compare.py) at commit `542094a`. A separate Python process extracts text or spreadsheet cell values and returns line differences. Formatting, images, layout, and formula expressions are outside its comparison scope. Empty extraction and unsupported binary formats return an error rather than a misleading empty comparison.

Each input is limited to 50 MiB, two million extracted characters, and 50,000 lines. Extraction and diffing share a 60-second timeout; at most two comparisons run per executor. WangH accepts serialized results up to 16 MiB. Timeout or disconnect kills and awaits the child process. The gateway and Terminals policy proxy propagate cancellation before response headers arrive, including a response racing with cancellation. The frontend displays a bounded subset of rows while keeping the complete difference counts.
