---
description: "官方侧栏品牌，不添加装饰性首页背景。"
kind: "package-reference"
---

# @deepseek-ai/dsh-client-ui-brand-official

[English](README.md) | 中文

## 概述

本包让以 `official` profile 构建的客户端显示 DeepSeek Harness 侧栏品牌图形。其他构建 profile 保留原有品牌。会话背景和布局保持原样，不挂载装饰 Canvas，也不请求专用动画资源。

## 目录

- [使用本包](#use-this-package)
- [理解实现](#understand-the-implementation)
- [进一步探索](#further-exploration)
- [模型体验](#model-experience)
- [已知限制与延期工作](#known-limitations-and-deferred-work)
- [开发备注](#dev-note)

-----

<a id="use-this-package"></a>
## 使用本包

随产品提供的 Web 与 Desktop 组合已挂载本插件。`official` 客户端构建会注册 DeepSeek 侧栏图形。

### 选择 profile

`DSH_CLIENT_BUILD_PROFILE` 决定渲染哪个侧栏品牌。`official` 构建显示官方侧栏标志和名称；其他构建 profile 保留外壳的原有回退。本包不占用会话首屏标志或背景 frame。

### 替换品牌

自有身份的部署不组合本包，而是组合另一个占据侧栏 slot 的包。本包保留会话首屏标志和 frame 的原有回退。品牌图形通过 slot 组合，不通过配置替换。

-----

<a id="understand-the-implementation"></a>
## 理解实现

<details>
<summary>实现细节——点击展开</summary>

两个侧栏填充作为一组声明感知的注册安装：嵌套的 `ctx.slots.inject()` 等待侧栏声明，在声明消失时一并撤回，HMR 期间不会留下残缺的品牌混合。浏览器半部是 [`src/client/index.ts`](src/client/index.ts)；node 半部是空的 Loader 席位。浏览器标题由构建环境 `DSH_CLIENT_TITLE` 控制。

</details>

-----

<a id="further-exploration"></a>
## 进一步探索

当品牌面不够用时阅读以下页面。它们从本包占据的 slot 进入渲染这些 slot 的外壳。

- [ui-sidebar](../ui-sidebar/README.zh.md)——声明 `sidebar.brand.mark` 与 `sidebar.brand.name` 并渲染其回退。
- [ui-conversation](../ui-conversation/README.zh.md)——声明会话首屏标志与 frame，本包保留其原有回退。
- [Web 客户端架构](../../../docs/subsystems/web-client.zh.md)——浏览器插件行如何加载并注册 slot。

-----

<a id="model-experience"></a>
## 模型体验

无，因为本包只贡献浏览器呈现；这里没有任何内容进入模型请求。

#### KV Cache 影响

无；本包既不组装也不发送提供方请求。

## 已知限制与延期工作

<a id="known-limitations-and-deferred-work"></a>


这些限制界定了品牌呈现的供给方式。它们是当前包约束，不是品牌设计对比或任务积压。

- **只有一组填充**——替代呈现属于占据相同 slot 的另一个 Cordis 包。
- **浏览器标题独立**——`DSH_CLIENT_TITLE` 在构建时选择标题文本，而非通过 UI slot。

<a id="dev-note"></a>
### 开发备注

<details>
<summary>维护者的工作上下文——点击展开</summary>

无。

</details>
