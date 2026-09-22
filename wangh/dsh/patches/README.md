# Runtime dependency patches

The PI AI 0.85.1 patch retains the installed catalog and dependencies. It backports the FIFO event queue, provider-specific bodyless context-overflow detection, capability-based Gemini thinking controls, and requested Anthropic model identity from the local PI source at `36b60d2e8`. Google and Anthropic wire behavior follows upstream commits `16235fd93` and `1283afd0d`; context-overflow classification follows `661619e87`. Changed JavaScript files omit their original source-map references because those maps describe the unpatched release.

PNPM applies this patch through `patchedDependencies` during installation. The keyless PI compatibility tests exercise the installed dependency rather than a second implementation.
