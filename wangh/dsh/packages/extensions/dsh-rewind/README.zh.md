# dsh-rewind

DeepSeek Harness 插件：**就地回退对话到任意更早的用户消息**。<br />同窗口内完成，不新建分支、不换窗口，即 Claude Code 风格的 `/rewind` 语义。

[English](README.md) | 中文

[![npm version](https://img.shields.io/npm/v/dsh-rewind-plugin.svg)](https://www.npmjs.com/package/dsh-rewind-plugin)
[![npm downloads](https://img.shields.io/npm/dt/dsh-rewind-plugin.svg)](https://www.npmjs.com/package/dsh-rewind-plugin)
[![tests](https://img.shields.io/endpoint?url=https%3A%2F%2Fgist.githubusercontent.com%2FSiriLee%2Fdb3b9260351c2b26eb3d201c2ed29df1%2Fraw%2Fbadge.json)](https://github.com/SiriLee/dsh-rewind/actions/workflows/ci.yml)

![回退到更早的消息](../../../../../subproject/plugin/dsh-rewind/docs/preview.zh.svg)

刻意聚焦、保持极简，只做一件事：**就地回退到任意远的用户消息**。

- **就地消息回退**——目标消息及其之后的内容同时从**模型上下文**和**渲染对话**中撤回，目标消息文本自动回填输入框。始终在原会话内完成，不新建分支、不残留副本。
- **仅回退对话**——恢复模型上下文和渲染对话，工作区文件保持不变。
- **安全保障**——会话日志仅追加回退标记，从不删改；工作区文件不会被改写；**完备测试**，随 DSH 升级长期维护。安全模型：[docs/security-model.md](../../../../../subproject/plugin/dsh-rewind/docs/security-model.md)。

## 效果预览

每条用户消息的操作行都有一个 **↶ 回退** 按钮。点击后弹出确认对话回退的浮层。还可以通过 **`/rewind` 和 `/undo` 命令**便捷地选择和回退。

<table>
  <tr>
    <td align="center"><img src="assets/screenshots/rewind-button.png" width="440" alt="用户消息旁的 ↶ 回退按钮"><br><sub>用户消息旁的 ↶ 回退按钮</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="assets/screenshots/rewind-candidates.png" width="440" alt="/rewind 候选面板"><br><sub>/rewind 候选面板</sub></td>
  </tr>
</table>

## 安装

**命令行**：

```sh
dsh plugin --profile <name> add dsh-rewind-plugin
```

**图形界面**：**插件**页 → **添加插件** → 填入 `dsh-rewind-plugin` → 安装。

<img src="assets/screenshots/add-plugin.png" width="600" alt="「添加插件」弹窗：在输入框填入 dsh-rewind-plugin"><br>

默认安装适配最新的 DSH 稳定版本。若你的 DSH 版本不同，请在 [Releases](https://github.com/SiriLee/dsh-rewind/releases) 页面找到匹配的插件版本。

> [!WARNING]
> npm 上的 `dsh-rewind` 属于其他作者，请用 `dsh-rewind-plugin` 安装。

## 使用

1. 在对话中找到要回退的那条用户消息，或输入 `/rewind`（或其别名 `/undo`）打开回退菜单。
2. **选中它。** 小浮层确认对话回退。
3. 对话还原后，所选消息的原始提示词会回填到输入框，可重新发送或编辑。

**键盘操作**：候选列表与确认浮层支持 ↑↓ 移动、Enter 确认、Esc 取消。

<details>
<summary><b>边界说明</b></summary>

- **回退内容完整保存**——被撤回的内容仍在日志中，可在「轨迹」面板查看；也可禁用插件让它们重新显示（仅界面）。
- **回退无法原地撤销**——但可以先禁用插件让被撤回的内容重新显示，再在回退前的位置上点「在新对话中分支」，新会话的上下文即可包含这些内容。
- **插话也能回退**——模型尚未读取的 `steering` 插话消息，同样可作为回退目标，不会打断当前生成。
- **回退已读消息会打断当前正在运行的回合**——确保回退的安全执行。

</details>

## 卸载

```sh
dsh plugin --profile <name> remove dsh-rewind-plugin
```

本插件的配置项保存在当前 Profile 的配置文件 `cordis.patch.yml` 中。如需彻底清理，可手动删除对应条目。

## 本插件的作用

相较于默认行为，本插件带来的变化：

| 维度 | 默认行为 | 本插件 |
| --- | --- | --- |
| 对话回退 | 新建分支对话 | **就地回退**——不用新建会话分支、不切窗口，也不产生残留会话副本 |

## 原理

整套设计只有一条主线：**对话回退「只遮蔽、不删除」**，使用 DSH 原生的「隐藏 + 替换」机制。

### 1. 对话回退：一次「遮蔽」，而不是「删除」

`append-only` 是铁律：会话日志只追加、从不改写——这是可审计与信息安全的地基。回退从不动历史，它只做一步：往日志末尾追加一条 **“空消息”标记**，把目标消息及其之后的全部内容「遮蔽 + 替换」掉，让模型和界面都只看得到目标之前的部分。

- **同一份日志**——只在当前会话的日志做简单追加，不新建会话、不新建分支，因此不会留下残留和副本；
- **标记是规范的**——采用与官方 `/compact` 相同的「隐藏 + 替换」：`/compact` 把一段历史压缩成摘要，`/rewind` 则换成一条“空消息”标记。由于其规范性，DSH 的日志重放、压缩、续接检查都能正确识别它，绝不会把它误认为真实对话；
- **替换内容无感**——模型对标记忽略、无感（实测验证）。配合插件对界面显示的处理，模型和你看到的对话就是目标消息当时的样子；
- **记录完整保留**——因为是「遮蔽」而非「删除」，被撤回的内容完整留在日志里，可审计、可追溯，原则上也能手动恢复。

> **设计要点**：整个对话回退就是**一条**追加。它确定、可审计，且因为日志从未被破坏，回溯是「干净的」——用最小的动作，实现最完整的语义。



## 范围与分工

本插件刻意保持轻量、聚焦「对话回退」这一件事，以下场景**不属于它的职责**，各自有更合适的归属（见[设计边界](../../../../../subproject/plugin/dsh-rewind/docs/boundaries.md)）：

- **子代理的编辑**——不追踪，子代理会话内也不提供回退：子代理运行在自己的会话里，其备份无法由父会话的回退还原，因此也不会为子会话保留备份。
- **fork / 分支回退**——DSH 已内置「在新对话中分支」功能，不重复造轮子。

## 兼容性

- 支持的 DSH 版本由 `package.json` 的 `engines.dsh` 声明。
- 兼容性定义、验证方法与版本对齐详见 [docs/compat/audit.md](../../../../../subproject/plugin/dsh-rewind/docs/compat/audit.md)。

> [!WARNING]
> 本项目与 DeepSeek Harness 均处于开发者预览阶段。可复现环境请 pin 精确版本，并阅读上述行为说明。

## 已知限制

1. **轮次导航保留已回退轮次**——左侧轮次导航为已回退轮次保留「未加载」刻度，悬浮可预览已撤回内容。仅显示差异，无功能影响。
2. **较远回退可能显示空白**——回退目标早于已加载的历史时，对话区会显示空白；需点击「加载更早」往前翻，才能看到历史对话。

> [!NOTE]
> 本插件提供浏览器端诊断输出；详见 [浏览器诊断](../../../../../subproject/plugin/dsh-rewind/docs/compat/diagnostics.md)。

## 引擎契约

dsh-rewind 提供这份契约。第三方 DSH 插件可将 dsh-rewind 作为回退引擎，通过接口调用其核心功能，并提供自己的入口。

- **动作界面**：添加按钮、菜单项或选择器，并自行设计用户如何从撤回内容继续——回填、编辑或其他方式。声明接管动作界面可替换原生触发入口，本插件的控件随后隐藏。
- **按钮级接管**：只隐藏行内回退按钮，由自己的按钮打开引擎面板。
- **命令**：新增调用引擎的命令，或接管 `/rewind` 与 `/undo`；接管期间引擎会注销自己的命令。
- **效果**：回退对话；契约只接受 `conversation` 模式。
- **目标**：预览和提交必须且只能携带 `messageId` 或 `seq` 之一。消息按钮发送 `messageId`，由所属会话解析日志位置。WebUI 转发接口在当前用户所属对话内保留两种形式。
- **打包**：可选把引擎作为组件打包进你的插件，由你的插件承载它的配置。

细节见[引擎契约](../../../../../subproject/plugin/dsh-rewind/docs/contracts/engine-v1.md)与[接入指南](../../../../../subproject/plugin/dsh-rewind/docs/contracts/integration.md)。

## 安全

本插件只向会话日志追加回退标记事件，从不删除或改写已记录的历史。工作区文件不会被改写。不触碰你的 git 仓库，无网络请求，不访问任何凭据。完整安全模型：[docs/security-model.md](../../../../../subproject/plugin/dsh-rewind/docs/security-model.md)；漏洞报告政策见 [SECURITY.md](../../../../../subproject/plugin/dsh-rewind/SECURITY.md)。

## 开发

```sh
npm install            # devDeps from the npm registry
npm run check          # one-shot full gate: typecheck + build + test + verify:host + pack --dry-run
npm run typecheck      # tsc on all three surfaces (host + client + client-test)
npm test               # vitest: all unit and compatibility suites
npm run build          # esbuild: lib/index.js (host ESM) + lib/client.js (loader closure) + .d.ts
node scripts/verify-host.mjs   # end-to-end verification of the built artifact
```

`prepack` 在打包前执行完整构建，所以 `npm pack` / `npm publish` 总会产出完整的 `lib/`。请从 npm 或打好的 tarball 安装——git 检出的源码里没有构建好的 `lib/`。

维护者：源码布局与架构见 [docs/architecture.md](../../../../../subproject/plugin/dsh-rewind/docs/architecture.md)，harness 接口参考见 [docs/harness-reference.md](../../../../../subproject/plugin/dsh-rewind/docs/harness-reference.md)。

贡献指南：[CONTRIBUTING.md](../../../../../subproject/plugin/dsh-rewind/CONTRIBUTING.md)

## 发布

通过 GitHub Actions Trusted Publishing（OIDC，无存储 `NPM_TOKEN`）发布：推送 `v<版本>` tag，CI 即带 Sigstore provenance 发布。

```sh
npm version patch && git push origin <branch> --tags
```

一次性 npm 侧配置与完整流程：见 [docs/release/release.md](../../../../../subproject/plugin/dsh-rewind/docs/release/release.md)。

## 许可

[MIT](LICENSE)

## WanglabAI alpha.4 适配

本地包采用 `dsh-rewind-plugin` 0.27.0-alpha.1。已保存的用户消息使用 DSH 原生消息操作和 `messageId`，命令及引导消息可继续使用 `seq`。嵌入 WebUI 核对当前用户的会话归属后，将请求转发给 DSH Host。

- `POST /api/dsh-rewind/v1/preview` 接受 `{"sessionId":"...","messageId":"..."}`
- `POST /api/dsh-rewind/v1/commit` 接受 `{"sessionId":"...","messageId":"...","headSeq":122,"mode":"conversation"}`
- `POST /api/dsh-rewind/candidates`：`{"sessionId":"..."}`

成功响应为 `{ok:true,value:...}`，错误响应为 `{ok:false,error:{code,message}}`。本地化版本只支持 `conversation` 模式；文件检查点和工作区还原未接入共享 Worker。`conversation` 模式仍通过 Session 的 surface replacement 原子撤回上下文。
