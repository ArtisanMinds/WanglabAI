# Agent Note: Run-Stable Native Replay Identity

Status: implemented

English | [中文](2026-08-23-run-stable-native-replay-identity.zh.md)

## Problem

One durable WangH session can span several Agent Runs. Each Run needs a distinct `wanglab-run-*` provider because that id owns its relay credential, tool authority, usage attribution, and cleanup. Native provider history can also contain replay-only metadata such as Gemini thought signatures, but pi-ai replay state identifies its source by provider, API, and model. Replacing the provider on the next Run either loses valid same-session metadata or tempts the host to reuse an authorization identity beyond its Run.

## Decision

Run-scoped provider ids remain the only identities used for routing, authorization, credentials, usage, and cleanup. WangH separately supplies an opaque `replayIdentity` in the private `llm-pi-ai` provider profile. It hashes the durable Agent Session id, canonical API, public and catalog model ids, catalog provider, and a credential-free upstream connection fingerprint. The connection fingerprint includes the normalized endpoint, API type, enablement, and configured model mappings; it excludes credentials, headers, the Run id, and the reorderable connection-array index.

`llm-pi-ai` captures one immutable profile snapshot for both history conversion and the current stream. Profiles without `replayIdentity` continue to read and write replay envelope version 2. Profiles with the field write version 3. Version 3 history retains native signatures only when replay identity, API, and model all match the captured target; the adapter then rebinds only the in-memory provider field to the current Run route. Any mismatch, including one hidden behind an unchanged provider id, converts the message to `dsh-foreign` history and removes native signatures.

Version 2 validation remains strict against its recorded provider, API, model, and durable content. The replay envelope stays adapter-private metadata inside the existing model message source, so the Harness session event format does not change.

## Alternatives considered

**Use one stable provider id per session.** This would satisfy pi-ai's same-model check, but it would also merge relay credentials, tool authority, usage attribution, and cleanup across Runs. A replay optimization cannot redefine those security and billing owners.

**Drop native signatures whenever a Run changes.** Provider-neutral text history is safe, but Gemini can require thought signatures when replaying native reasoning or tool blocks. Discarding valid metadata on every continuation weakens multi-turn fidelity for no model or upstream change.

**Match only the public model id or endpoint.** Administrators can reuse an alias, and one endpoint can expose several protocols and model mappings. Those values alone cannot prove that historical native metadata belongs to the current route.

## Consequences

Same-session continuations preserve native replay metadata across ephemeral Run routes without widening any Run's authority. A model, protocol, session, endpoint, or connection-mapping change degrades only the affected historical message to provider-neutral content instead of sending stale signatures upstream.

The fingerprint deliberately treats a relevant connection edit as a replay identity change. This may forgo reusable metadata after an administrator changes routing configuration, but it fails toward portable history and never stores a secret in session state.

## Testing

Backend tests pin fingerprint stability across connection reordering, secret exclusion, and identity changes at every replay-relevant input. `llm-pi-ai` tests pin version 2 compatibility, version 3 emission and provider rebinding, immutable profile snapshots, and signature removal for identity, API, model, and same-provider mismatches.
