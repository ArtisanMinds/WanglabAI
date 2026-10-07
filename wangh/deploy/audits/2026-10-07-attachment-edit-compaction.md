# Attachment, editing and compaction repair

Release: `0.8.0-20261007-203800`. No paid model calls or production database
rewrites were used to investigate or verify this repair. `VERSION_NOTES.md`
remains unchanged.

## Responsibility and evidence

The upload-reading regression belongs to the Wanglab Executor integration.
DSH now projects every generic file to a text handle before selecting the
provider transport. Our filesystem adapter did not implement the host-to-Executor
path contract, so that common projection reported an unavailable file even
though the upload and workspace commit succeeded.

The retained 20:43 record used GPT-6.1-Sol/OpenAI Responses. It had the `read`
tool and ended normally without calling a tool. The 20:50 record used
Claude-Sonnet-5-5/Anthropic Messages and subsequently read the same attachment
successfully. Both system prompts were exactly 3,259 bytes with SHA-256
`b746c5af3dae0dbadccb112301980da42419ca671285dc7292787b50f053afff`;
all eight tool schemas were identical. The model-dependent decisions exposed
one shared integration defect, rather than different system prompts or a
Responses-only upload error. Business text and attachment contents are not
included in this record.

System contributions come from the common Chat/minimal or Work/standard preset
and enabled tool plugins. Model selection updates variables and routing, rather
than injecting another WebUI system prompt. The current upstream preset is
retained; the old WangH prompt is not stacked onto it.

## Repair

- Reuse the existing authenticated Executor route to resolve owned native file
  identities. Recover older upload metadata without rewriting durable history.
- Verify the committed bytes before publishing a readable path; use bounded
  metadata/digest caches and stream hashing. Recently written or future-dated
  files bypass the digest cache to handle coarse filesystem timestamps.
- Preserve request isolation, cancellation and batching. Ordinary text requests
  add no attachment RPC. Older Executors use the existing file-range reader
  when the new verification action is unavailable.
- Restore file-bearing message editing through the existing composer and fork
  flow. Retain original references and workspace commits; stage the existing
  bytes only for the new native session receipt.
- Restore the actual 0.7.3 `localizeCompactOutcome` implementation in its new
  ui-chat owner, with current outcome aliases and the shared compact icon.
  The previous compaction failure also required the foreign-image-reference
  adapter fix; durable diagnostics are retained.
- Share canonical folder files through explicit, retryable prepare/import
  receipts. Preserve originals, private caches and native history identity;
  directory collision aliases also govern tool and terminal paths.
- Adopt compatible running Executors during an image change. Preserve private
  binds and processes; replacement follows the existing idle lifecycle.

## Verification and limits

Focused source checks passed for native references, edited receipts, folder
imports, model projection, compaction locale/state and lifecycle. Thirty runtime
contract checks also passed against the actual packaged Worker, including the
common GPT/Claude/Gemini/DeepSeek file projection. These are keyless adapter
checks, not paid calls to each upstream model.

Packaged-file comparison verified 4,897 WebUI files, 835 Worker files and the
Executor gateway. The same isolated readiness runner passed nine candidate
samples with the public model intact and no model requests. Its small synthetic
comparison did not show a warm-navigation improvement. Cold plugin loading
remains a measured cost; it is not claimed to be a full-site speed acceptance.
See the release directory's `acceptance/latency/comparison.json` for the rebuilt
artifact qualification and timing details. The private fixture containers,
network and temporary state were removed without a global Docker prune.

Production data, uploads, workspace originals and formal migration backups are
retained. A deleted conversation or original is not resurrected from residual
native logs. Old running Executors may retain their prior image until the
normal idle lifecycle replaces them.
