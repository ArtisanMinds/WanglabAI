---
description: "Records a persistence type transition and its compatibility acknowledgement."
kind: persistence-change
---

# 2026-11-10-wanglab-rc1-local-extensions

English | [中文](2026-11-10-wanglab-rc1-local-extensions.zh.md)

## Summary

This same-version acknowledgement records 18 durable roots changed by the WangH integration with the rc.1 kernel. The extensions retain native-context content and stream records, saved assistant text edits, explicit tool and skill choices, chat-tag and hosted-search request records, optional native image settings, model and summary effort, and provider usage and cost metadata. The permission-change source adds producer attribution with the existing context forms. The Session header remains V4; this record does not replace the finalized V4 baseline or introduce a database schema migration.

## Table of Contents

- [Declaration](#declaration)
- [Compatibility](#compatibility)
- [Verification](#verification)
- [Dev Note](#dev-note)

<a id="declaration"></a>
## Declaration

```yaml persistence-change
schemaVersion: 1
id: 2026-11-10-wanglab-rc1-local-extensions
baseline: false
changes:
  - root: "event:agent/inbox/spliced"
    previous: "2026-10-13-liveshare-share-viewer-principal"
    after: "5622686cd483268db62ec2a239dbca9902d01d0abcd5dfacbac0c3a52ea1336f"
    decision: same-version
  - root: "event:assistant/attempt"
    previous: "2026-09-16-session-format-v4"
    after: "126e233a22db64a67ca218203439a8ce408a1d7671f2d1ef13a104a6c5ea9fbd"
    decision: same-version
  - root: "event:assistant/message"
    previous: "2026-09-16-session-format-v4"
    after: "a75e96da8643129854c13aa0c828978803efc6e635aaa51649062adcd650bf0a"
    decision: same-version
  - root: "event:assistant/text-edit"
    previous: null
    after: "80c9436588037d26ccf7e8fe761cb9eadc0f830d0f64e2ce39a693c34941ed2a"
    decision: same-version
  - root: "event:compaction/summary"
    previous: "2026-09-16-session-format-v4"
    after: "8921a2ff88ccbd3b4f70c9e7cf7fe73b79373a3b121a6f2d6318377ed104267f"
    decision: same-version
  - root: "event:developer/message"
    previous: "2026-10-13-liveshare-share-viewer-principal"
    after: "0bba6bba8bd03a2b24d25bee6752a5f48fa9751a11e7572e55c4145c354536b8"
    decision: same-version
  - root: "event:model/selection"
    previous: "2026-09-11-initial"
    after: "52e282205868c88d8cc693170c720bf5aaaf22b15d011df596c198eb262a5e0b"
    decision: same-version
  - root: "event:request/header"
    previous: "2026-09-16-session-format-v4"
    after: "8ede3e3513b292b1a2194ee64f2df3731f0e5a6f5d856aa1c224ea34ec5de604"
    decision: same-version
  - root: "event:session/chat-tags-llm-request"
    previous: null
    after: "d3a6322676424a998d6c8441756363df9bed0971feb7e5f64fc096a3932572a3"
    decision: same-version
  - root: "event:session/title-llm-request"
    previous: "2026-10-13-liveshare-share-viewer-principal"
    after: "3dbafaf207f23acaeb72ae73c5be412e1783ccd599b27ff2ab4cebc3fa278dd4"
    decision: same-version
  - root: "event:skill/selection"
    previous: null
    after: "a2de9e18e16a4286411f026eb5564ab483f4b4bafe568d0503e7caee97ceadcf"
    decision: same-version
  - root: "event:system/message"
    previous: "2026-09-16-session-format-v4"
    after: "c3c350fc90112324aeb614b754ed2d82eb4923a9a895eebfa5bf9fdf0255e695"
    decision: same-version
  - root: "event:team/message/queued"
    previous: "2026-09-16-session-format-v4"
    after: "1b1ce2be8b6a1a5fa7ab91429f510c4d3bc6b84a8bc0846022c63e7c06bd148a"
    decision: same-version
  - root: "event:tool/ptc-dispatch"
    previous: "2026-10-05-ptc-operation-metadata"
    after: "3db681b69d25a972de3c466ea3ce06c833b9cb34c5949b0a11c5765b0e9ce900"
    decision: same-version
  - root: "event:tool/result"
    previous: "2026-09-16-session-format-v4"
    after: "9810f608d991e54488704e526a670ccc084e421abe159a22b7740beccb74de2b"
    decision: same-version
  - root: "event:tool/selection"
    previous: null
    after: "248cbdf9e97ff07fe3be316464aed2a01c2c09f486e4473198d05f8995e7bb74"
    decision: same-version
  - root: "event:user/message"
    previous: "2026-10-13-liveshare-share-viewer-principal"
    after: "32ef28c7ec61a28578f47821fad32a9f010120b281a95b912ea0b9ff290d5966"
    decision: same-version
  - root: "event:web/hosted-search-request"
    previous: null
    after: "60f1efc2e4bbefd9c28df88a4e6ba6cab84cc629db2768b80cef8e76a4634001"
    decision: same-version
```

<a id="compatibility"></a>
## Compatibility

The current reader accepts supported historical generations through the existing adjacent-format converters. Historical WangH logs retain saved text, original usage and effort, correction references, and explicit consent; a read leaves the source generation unchanged, and a successful write publishes a successor while preserving that source. Added usage, image, effort, and text-edit-reference fields are optional. The two changed compaction-summary branches keep their original required fields and add only these optional fields and the native-context content variant. The permission-change branches add a new source kind; no existing context form is removed. Native message-source admission preserves well-formed external attribution without requiring its producer.

New required event and content identities are not a promise that an earlier reader can interpret them. The admission checks reject unsupported non-ignorable events or content instead of discarding them and preserve the original bytes on failure; unknown ignorable events remain opaque. These checks establish safe admission and refusal for the reviewed reader, not a tested downgrade to the production alpha.1 reader. That older reader has not been verified against every rc.1 output. Production rollback is therefore simplest before rc.1 writes new Session data; after new writes, retain all generations and assess the reader for the affected logs. No downgrade converter is introduced.

<a id="verification"></a>
## Verification

The current-tree structural review identifies 18 changed roots, 33 classified changes, and 575 unchanged types. The eight session-persistence-jsonl suites wanglab-upgrade, jsonl, zstd, current-event-admission, native-source-admission, native-developer-admission, content-admission, and migration-refusal pass all 503 tests. They exercise compressed and plain histories, read and write access, correction and consent preservation, malformed and future-input refusal, and original-byte retention. Fourteen existing keyless headless Session snapshot scenarios replay successfully, including all three compaction scenarios, file edits and writes, ordinary turns, and PTC resource, filesystem, image, and Python paths. The Python PTC replay uses the isolated Python 3.12 environment because the host system Python is 3.8; the production image already uses Python 3.12. These results do not claim full-build completion or older-reader downgrade coverage.

<a id="dev-note"></a>
## Dev Note

None.
