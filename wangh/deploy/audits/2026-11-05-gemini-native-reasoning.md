# Gemini native routing and Argon thinking levels

This supersedes the Argon Responses routing and effort policy recorded on 2026-10-22. Deployment is owned by the user; this task did not deploy, build, publish, or restart services. The user owns New API changes.

## Native probes

All probes sent Gemini `contents[].parts[]` and `generationConfig.thinkingConfig` to `/v1beta/models/gemini-4-argon:streamGenerateContent?alt=sse`. They used an independent arithmetic prompt with expected answer `4939`.

The selected gateway channel (884) explicitly rejected `MINIMAL`, `XHIGH`, `MAX`, `OFF`, and an invalid control, listing `low, medium, high` as its valid levels. `LOW`, `MEDIUM`, and `HIGH` reached an upstream error: `User location is not supported for the API use.` No successful completion through this selected channel is claimed.

The other configured channel (942), probed directly without changing its priority or credentials, completed `LOW`, `MEDIUM`, and `HIGH` with HTTP 200, answer `4939`, and finish reason `STOP`. It also completed `MINIMAL` and `XHIGH`, while rejecting an invalid control. Its native response includes `billing_usage.source=oai_chat`, zero separately reported thinking tokens, and no thought text. These results establish acceptance by that channel's conversion layer, not distinct native reasoning budgets.

The deployment policy therefore uses the common `LOW / MEDIUM / HIGH` contract. The gateway's selected channel still has a separate location availability problem at the end of testing.

Raw probe results are retained under `/home/wanglab/.cache/wanglabai/investigations/20261105-gemini-native/`.

## Source changes

- The production reasoning override maps Argon's `low`, `medium`, and `high` choices to native uppercase wire values. It removes `minimal` and `xhigh`.
- The existing provider startup migration moves `gemini-*` model IDs from other connections to the Gemini connection. It reuses connection slots, preserves native IDs, names and metadata, and is idempotent. Classification uses the upstream model ID, never the display label. The migration runs only under the existing enforced shared New API configuration.
- The model directory and dispatch policy test requires `google-generative-ai`, the `/relay/v1beta` base, the same three effort mappings, and rejection of unsupported efforts.
- The local `gemini-3.1-pro` alias, its price entry, and its dedicated router mapping were removed.
- The external-connection provider picker no longer offers MiniMax or Mistral.

## Administrator configuration

The administrator configuration migration was saved and read back unchanged: Argon now belongs to the Gemini connection, and Grok has its own Responses connection. Existing names, URLs, credentials, model metadata, and other model entries were preserved. Gemini 3.1 Pro was already absent from the current configuration.

New API's `supported_endpoint_types` behavior remains outside this repository's routing change; the user is handling New API and deployment.

## Validation

The earlier 132 focused backend tests passed across provider configuration migration, reasoning policy, Harness reasoning, provider model parsing, and stream completion. The migration tests cover mixed connections, model dictionaries, legacy aliases, metadata preservation, idempotence, and creation of a native connection when needed.

This revision passed 95 focused backend tests, 78 DSH Gemini/catalog tests, and 28 connection utility tests. The administrator configuration change was written only through the existing admin API and verified by an immediate full-object readback; no deployment or restart was performed.
