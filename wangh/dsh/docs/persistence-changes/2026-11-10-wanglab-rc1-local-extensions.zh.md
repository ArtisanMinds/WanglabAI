---
description: "记录持久化类型更改及其兼容性确认。"
kind: persistence-change
---

# 2026-11-10-wanglab-rc1-local-extensions

[English](2026-11-10-wanglab-rc1-local-extensions.md) | 中文

## 概述

本次同版本确认记录 WangH 与 rc.1 内核整合后发生变化的 18 个持久化根。扩展保留 native-context 内容及流记录、已保存的助手文本编辑、显式工具与技能选择、会话标签与托管搜索请求记录、可选原生图像设置、模型及摘要推理级别，以及服务方用量与费用元数据。permission-change 来源使用现有上下文形式添加生产者归因。会话头仍为 V4；本记录不替换已定稿的 V4 基线，也不引入数据库结构迁移。

## 目录

- [声明](#declaration)
- [兼容性](#compatibility)
- [验证](#verification)
- [开发备注](#dev-note)

<a id="declaration"></a>
## 声明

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
## 兼容性

当前读取器通过现有相邻格式转换器接受受支持的历史代。WangH 历史日志保留已保存文本、原始用量及推理级别、编辑引用和显式授权；读取不会改动源代，成功写入则发布后继代并保留源代。新增的用量、图像、推理级别及文本编辑引用字段均可选。发生变化的两个压缩摘要分支保留原有必填字段，只增加这些可选字段和 native-context 内容变体。permission-change 分支新增来源类型，没有移除既有上下文形式。原生消息来源准入无需安装生产者，即可保留格式正确的外部归因。

新增必需事件或内容标识不代表旧读取器能够解释它们。准入检查会拒绝不受支持且不可忽略的事件或内容，避免丢弃信息，并在失败时保留原始字节；未知可忽略事件仍作为不透明记录保留。这些检查证明已审阅读取器的安全准入与拒绝行为，并非面向生产 alpha.1 读取器的降级验证。尚未验证该旧读取器能处理全部 rc.1 输出，因此生产回退在 rc.1 尚未写入新会话数据时最直接；产生新写入后须保留全部代，并针对受影响日志评估读取器。本次不引入降级转换器。

<a id="verification"></a>
## 验证

当前树结构审查识别出 18 个变化根、33 项已分类变更和 575 个未变化类型。session-persistence-jsonl 的 wanglab-upgrade、jsonl、zstd、current-event-admission、native-source-admission、native-developer-admission、content-admission 和 migration-refusal 八套测试共 503 项全部通过，覆盖压缩及纯文本历史、只读及写入访问、编辑与授权保留、畸形及未来输入拒绝，以及原始字节保留。14 个既有免密钥无头会话快照场景均成功回放，包括三个压缩场景、文件编辑与写入、普通轮次，以及 PTC 资源、文件系统、图像和 Python 路径。宿主系统 Python 为 3.8，Python PTC 回放使用隔离的 Python 3.12 环境；生产镜像本来就使用 Python 3.12。上述结果不声称全量构建已经完成，也不声称覆盖旧读取器降级。

<a id="dev-note"></a>
## 开发备注

无。
