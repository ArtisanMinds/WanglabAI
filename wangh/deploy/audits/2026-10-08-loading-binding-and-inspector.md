# Loading, workspace binding and Inspector repair

Release `0.8.0-20261008-013113` updates WebUI and the four DSH Workers. The
Executor remains `0.8.0-20261007-203800`. Compose volumes are unchanged; there is
no database restore or release-wide migration. `VERSION_NOTES.md` is unchanged.

## Existing owners retained

- Draft folder changes update the existing execution binding rather than
  recreating the native Session. The host retains its ready conversation and
  composer while disabling interaction until the matching trusted ACK arrives.
  Metadata updates preserve the resolved public model and initialized catalog.
- The first Send captures the current binding before asynchronous preparation.
  Existing row locking, context-version checks and Run gates reject races.
  Files, previews, uploads and Terminal resolve the actual execution directory.
  Owned attachment receipts follow that directory without changing originals.
- A resident native follow failure marks the existing Session loading. Its
  current open promise waits for the replacement snapshot or terminal error;
  it does not create another follow or reset unrelated projection watermarks.
- Embedded Inspector retains the existing Trajectory/Chat view tabs without a
  duplicate title or global navigation.
- Existing sandbox policy and Work prompt variables use the Run's execution
  directory. Authorized context-only route metadata does not start Terminal or
  issue tool capabilities; a real tool request upgrades to its actual route.
- KaTeX caches at most 64 results and two million output characters. Display
  mode and TeX source distinguish keys, each miss uses fresh macros, and large
  results are not retained. MathML, source/copy and the formula DOM remain.

## Evidence

Evidence directory:
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261008-013113`.

- Final source GUI: 629 files, 10,152 passed, one skipped.
- Folder/backend checks: 324 distinct cases; resident readiness: 242 cases in
  eight suites; embedded tabs: 58 focused cases; KaTeX cache: 13 cases.
- Context-only routes: 24 backend cases; runtime context/binding/scopes: ten
  cases; related attachment/subprocess runtime: 33 cases.
- The final DSH and WebUI builds passed. Two earlier DSH build failures were
  caused by host-test fixture types; their logs are retained, not relabeled.
- Actual packaged bytes matched 4,897 WebUI files, 881 Worker files and the
  reused Executor gateway file. Offline DSH overlay replay passed.
- The same private fixture and seeded histories used for the prior production
  baseline were switched to the actual candidate images. Old `/app/build` and
  `/opt/dsh-runtime` artifact mounts were removed; fixture data was retained.
- Candidate folder A/B: 126.2/125.4 ms to observed editing, versus approximately
  227/217 ms in the original sample. Within each observer's own context, native
  Session, composer and content nodes stayed stable; the draft and public model
  remained visible. No native follow snapshot was emitted for either change.
- Candidate short history: 241.2 ms to editing. New after history: 176.5 ms.
  Synthetic long history: 637.6 ms to editing and 908.3 ms to the content
  checkpoint. Fresh browser: 1409.9 ms. Clicking New on an already blank
  conversation correctly remained a no-op, not a new-Session timing sample.
- Separate Trajectory/Chat check retained binding, iframe/document, editor,
  scroll and unsent draft, with no follow/create/history reads during the view
  transition. It is not a tool-specific Inspect-focus check.
- Both browser checks submitted no prompts, blocked no provider POSTs and
  recorded no page or console errors. Evidence was scanned for the private
  fixture credential. Production main/public identities and all five pinned
  image health states passed after activation.

## Limits and retained data

Measurements are bounded synthetic observations with DOM probes, not production
speed statistics. Cold means a fresh browser, not a cold server or disk. The
formula cache avoids repeated HTML generation but does not reduce DOM size.
The previously incomplete wider browser lane is not claimed as fully passed.
Real compaction-model validation and the latest Context/New API receipt and
billing-delay follow-up are separate work; these checks do not demonstrate
their completion.

A read-only audit located two existing malformed Unicode JSON rows in durable
chats, not ordinary drafts. The relevant scoped draft/history queries did not
reproduce the failure. Neither the original rows nor any user data were changed.
