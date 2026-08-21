# Agent Note: Bound Live-Agent Residency Without Deleting Durable Sessions

Status: implemented

English | [中文](2026-08-22-bounded-live-agent-residency.zh.md)

## Problem

A shared long-running Host may serve far more durable conversations than are active at once. Keeping every opened conversation's Agent, Session, plugin scope, tool registry, and reconstructed history resident until process shutdown makes memory usage grow with the lifetime conversation count rather than the active working set. Per-user Host processes avoid that accumulation only by duplicating the complete DSH runtime, which is more expensive at multi-user deployment scale.

Session persistence already makes an inactive conversation recoverable, and `AgentHandle.dispose()` already owns quiescent teardown. The missing decision was when a shared Host may use that capability without treating memory retirement as user-visible Session deletion or racing a new request for the same identity.

## Decision

`dsh-host-apiproxy` retains the `AgentHandle` for each ordinary Agent it creates, resumes, or forks. `liveAgentIdleTimeoutMinutes` controls Host-owned idle retirement and defaults to `0`, which preserves the general DSH default of unlimited residency. `liveAgentReapIntervalSeconds` controls the scan interval and defaults to `60`. Deployments that need a bounded resident set explicitly enable the timeout; WangH uses ten minutes with a thirty-second scan.

The gateway updates an owned Agent's last-use timestamp whenever a Host resolution returns that exact Agent and whenever its status changes. A scan may retire it only when durable Session persistence is present, the same Agent remains registered under the identity, its status is `idle`, its inbox has no pending message, no user question or approval is pending, no owned background job is `running` or `stopping`, and the idle timeout has elapsed. Agents owned by other Host mechanisms are outside this table and are not retired by the gateway.

Retirement calls and awaits the handle's disposer. The normal Agent lifecycle reaches quiescence, flushes the Session, unregisters the Agent and Session, and tears down the Agent scope. The durable artifact, Workspace membership, archive state, and Session-list metadata remain. The host event stream suppresses `host/session-removed` only while this retirement owns the disposal, so connected clients keep the conversation and a later `session.list` returns the same durable identity.

Each identity has one retirement promise. Every generic resolve, explicit create/resume path, and cold resolver waits for that promise before reading the live registry. A request therefore either reuses the old Agent before retirement begins or resumes after its disposal reaches quiescence; it cannot publish a replacement while the old scope is still unwinding. If disposal fails and the exact Agent remains registered, the gateway retains its handle, refreshes its last-use timestamp, logs the failure, and lets a later scan retry.

Cold access follows the existing persistence resolver. It reconstructs the Session and its recorded preset through the normal resume path, retains the new handle, and continues under the same opaque Session identity. Retirement adds no durable event or format and does not change model-visible history.

## Alternatives considered

**Keep every Agent until the Worker restarts.** This keeps the first access fastest but lets a shared Worker's memory grow with every conversation ever opened during its uptime. Restarting the Worker as garbage collection also interrupts unrelated active conversations and discards the latency benefit of a hot shared runtime.

**Run one complete DSH process per user.** This bounds each process's conversation set but duplicates runtime code, provider catalogs, plugin graphs, and baseline memory for every active user. Lightweight user execution isolation belongs in the executor layer; it does not require duplicating the Host control plane.

**Delete the Session when its Agent becomes idle.** Idle is a resource state, not user intent. Emitting `host/session-removed` or deleting persistence would make an optimization erase conversation history and break cold resume.

**Dispose without a per-identity fence.** A new resolver could observe the old Agent during asynchronous teardown or publish a replacement before its scope and Session detach. Waiting for one retirement promise preserves the live-identity uniqueness guarantee.

## Consequences

Shared Workers keep provider and plugin infrastructure hot while resident Agent memory tracks recently active conversations. A conversation's first access after retirement pays the existing cold-resume cost, and deployments choose that trade-off through the timeout. Memory retirement remains invisible in conversation lists and durable data, while actual Session deletion still emits its normal removal event.

The policy depends on every deferral source being represented by the inbox, interaction registries, or job registry. A new Host-owned activity that can outlive an idle Agent must either keep the Agent non-idle or join the retirement eligibility check.

## Testing

API Remote tests pin the retirement fence and handle retention around cold resume. The ApiProxy lifecycle test holds retirement while inbox work is pending, then verifies quiescent disposal without `host/session-removed`. Configuration tests pin the disabled default and validated timeout and scan interval. The eligibility checks for pending interactions and active jobs share the same scan predicate but do not yet have dedicated branch tests.
