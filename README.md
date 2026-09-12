# WanglabAI

WanglabAI `0.6.2` 是一个以 OpenWebUI 为控制面、DSH 为原生 Agent
界面与会话运行时、Terminals/OpenTerminal 为隔离执行边界的多租户 Harness。

正式服务在 [https://seuai.chat](https://seuai.chat)，宿主端口为 `3001`。
数据库、Redis、上传文件、会话历史和工作区保存在 SATA，部署名称统一使用 `wanglabai`。

## 产品主路径

- OpenWebUI 保留登录、用户/组权限、管理员模型管理、左侧对话与文件夹、附件、
  标题生成、订阅/余额及兼容 API。
- DSH 原生界面负责 Chat、Trajectory、模型选择、reasoning effort、右侧 Files
  工具区、底部多标签 Terminal Dock、工具循环和会话恢复。
- WangH 控制面负责模型可见性投影、Chat/DSH Session 绑定、Run 准入、项目绑定、
  cwd 派生、搜索中继、计费和多租户校验。
- Terminals 为正在使用执行能力的用户懒创建一个隔离 executor；executor 不运行
  DSH，只提供文件系统、Shell、OpenTerminal 与签名 capability gateway。

登录、注册、打开首页和空白新对话都不会创建用户 executor。首次文件、Shell 或
Terminal 操作才会创建，同一活跃用户的多个对话复用该 executor，并由服务端派生
的对话或项目 cwd 隔离。

## 容量基线

- 4 个常驻、多会话 DSH Worker，不是每用户一个 DSH。
- 全局默认准入 64 个 Run，单用户最多 4 个并发执行任务。
- UI Terminal 与模型 Terminal 工具是不同 PTY，但都分别限制为每用户最多 4 个。
- DSH 空闲 Agent 10 分钟释放热内存；executor 空闲 30 分钟删除容器但保留数据。
- 500–1,000 个注册账号只增加数据库记录；20+ 常驻用户不会线性增加 DSH 进程。

扩容依据是活跃 Run、DSH event-loop 延迟、provider 延迟、executor 冷启动率与宿主
资源，而不是注册用户数。部署资源与持久卷见
[生产配置](wangh/deploy/production/compose.json)。

## 已移除的旧能力

旧 OpenWebUI Functions、Tools、Prompts、Skills、Retrieval、Pyodide、Code
Interpreter、浏览器直连 Terminal/Tool Server 管理入口已经移除或返回明确 `404`。
原生模型管理、对话文件夹、附件与兼容聊天/生图接口仍是产品依赖，不属于待删除
遗留。

WangH 公开 `Chat` 与 `Work` 两个内置模式；它们继续沿用 DSH 兼容 id `minimal` 与
`standard`，但界面不暴露这些内部名称、Cordis composition 或旧 Creator 术语。
基础文件处理、文档工具、终端和网页读取自动开启。`Chat` 的网页搜索由用户切换，
`Work` 自动开启搜索、规划、后台作业、子代理和交互询问。市场展示各模式的实际能力；
输入区拓展菜单提供搜索、目标和市场入口。管理员管理的模型是用户模型目录的唯一来源，模型
协议、头像、标签和访问权限不由 DSH 数据库自行扩充。

模式只在对话开始前决定 Harness 能力组合；切换模型只更新该会话的模型路由与
reasoning effort，不重挂 DSH 界面，也不重新组装工具图。reasoning effort 优先使用
用户对精确模型的上次选择，否则由 DSH adapter 的 `defaultEffort` 决定；WangH 不按
模型名称猜测档位，也不创建或发送 `default` 伪档位。

DSH 模型路由使用官方 `llm-pi-ai` profile：provider 声明
`catalogProvider`、`api`、`baseURL`、`apiKeyEnv`，每个模型声明 `id` 与可选的
`catalogModelId`。OpenWebUI 的 `api_type` 只用于管理员连接发现，不进入 DSH 请求体。
Chat Completions、Responses、Anthropic Messages 与 Gemini `v1beta` 请求由 DSH 原生
adapter 生成，WangH relay 只解析精确上游模型 id，不改写消息、工具、thinking、
reasoning、缓存或 usage 字段。

所有会话模型都通过各自原生协议接收 DSH `web_search` 与 `web_fetch` 函数工具；
搜索调用 `wanglab-mcp` 中立检索 provider，抓取调用 DSH HTTP provider，不再发起
第二个模型请求，也不把 GPT、Claude、Gemini 或 Grok 的工具调用转成 DeepSeek 搜索。

## 正式部署

```bash
docker compose --env-file wangh/deploy/production/.env -f wangh/deploy/production/compose.json up -d
```

正式版本 0.6.2 使用 3001 端口，对外地址为 https://seuai.chat。
部署与数据位置见 [wangh/deploy/production/README.md](wangh/deploy/production/README.md)。上游 DSH、
Terminals 与 OpenTerminal 必须通过 `wangh/deploy/sync-wangh-upstreams.py` 的锁定
版本和 overlay 流程更新，不能直接覆盖子目录。

完整版本记录见 [VERSION_NOTES.md](VERSION_NOTES.md)。
