# 文件夹共享、搜索预览与显示设置

本批接续已部署的 `0.8.0-20261007-055404`。修复仍在开发，发布目录的 `release.json` 才是部署依据。保留 V4 会话、原文件路径和既有用户设置，不修改 VERSION_NOTES.md。

| 用户反馈 | 已确认原因与复用方向 | 负责人 |
| --- | --- | --- |
| 同一文件夹下文件不互通，移入的历史对话尤其明显 | 移动只更新 `folder_id`，历史会话仍保持原始执行目录。复用 `agent_files` 文件夹范围及列表、读取和文件管理，将共享根和该文件夹的旧会话文件提供给统一 Files 入口。保留原文件、原会话标识和不可变 cwd。 | reuse_backend_audit / folder_shared_files_ui |
| 移动后当前界面、源文件夹和目标文件夹陈旧 | 共用移动 API 发布成功事件，沿用常驻界面绑定和已有列表缓存更新；不新建原生历史或重新加载整个 iframe。 | restore_attachment_folder_ui |
| 搜索很慢且无法打开对话 | 生产日志确认压缩 HTML 被当 UTF-8 文本读取；只读检查器还留有旧点式 RPC 和旧流协议。复用现有解压策略、当前 Remote 与 ScopedStreams，并取消过期选择。 | reuse_diff_inventory |
| 分支、文件改动与文件类型图标不一致 | 分支匹配用户指定 Split 图形，Diff 使用独立圆角边框。React 和宿主文件类型共用已有静态图形和分类，不新增图标库。 | shared_icon_consistency |
| Files 旁加号点击无效，且打开文件后仍需恢复文件夹视图 | 该按钮新增 guide，而嵌入模式立即将 guide 换回 Files。按用户纠正保留加号，嵌入模式直接打开或聚焦 Files；关闭 Files 或打开文件预览后仍能恢复目录，非嵌入行为不变。 | host_acceptance_reuse |
| 消息显示设置是否生效 | 五项已存在真实消费者；`renderMarkdownInPreviews` 缺少宿主到原生桥及文件预览消费者。接回原字段，在打开的 Markdown 预览中实时生效。 | restore_model_display |
| equation 中的 label 使公式显示源码 | KaTeX 拒绝 `\\label`。复用原生宏消费标签元数据，保留原文、MathML annotation 和复制内容。 | restore_search_registration |
| 长时间停留后显示会话不可用，无法再输入 | 正常闲置回收被发成会话移除，驻留客户端删除了绑定和模型投影。区分运行实例休眠与持久会话删除，复用现有 follow／resume；保留草稿和选择，在再次交互时按需恢复，不禁用资源回收。 | restore_attachment_folder_ui |

共享文件入口按用户和当前文件夹成员解析；移出后不继续授权旧虚拟入口。原生工具的受限模式原本只授权运行 cwd，因此共享目录的文件引用还需接通现有短期 Executor 能力。目标路径仅作为提示，服务器核对当前用户和文件夹成员后以现有 token.cwd 授权匹配目录；不改不可变 cwd、历史或 Executor 协议，不全局扩大到用户工作区。

验证针对本批实际入口，包括只读搜索协议、文件读取及引用、原设置消费者和已有 Markdown 渲染。历史版本的装配通过不能替代这些新入口的验证。不得调用付费模型、保留额外预览端口，或删除运行镜像、回退镜像、源代码和迁移备份。

## 最终装配发现的 Files 兼容修正

当前装配的 `workspaceFiles/list` 在旧 Executor 不提供批量列表时停留在 Reading。实际 WebUI 栈已到达 `_list_many` 的 404/405 回退，并在 Terminal 转发中重读已消费的原生 POST 请求体，直到浏览器断开。`agent_files._list` 现明确使用既有 `_request_with(method="GET")`，沿用其空请求体隔离；没有更换文件读取器或修改共享范围。

另将 `dsh_web._proxy_workspace_resource` 共享列表的 REST `workspace_file` 类型映射为原生 `file`。复用既有列表投影，保留目录名称、虚拟路径、原始绝对地址和 `shared` 标记。仅两处 Python 适配改动，Worker、前端及用户数据不变。

针对检查通过 56 项，耗时 3.22 秒。新增用例通过真实 typed HTTP 入口验证消费过请求体的 POST、批量接口 404/405 回退和真实 REST 文件投影，不 mock 成原生文件类型。输出保存在候选证据 `evidence/folder-fallback-files-final.log`；实际装配复核由发布负责人继续执行，以上结果不替代部署确认。
