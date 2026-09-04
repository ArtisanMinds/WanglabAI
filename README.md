# WanglabAI

WanglabAI `0.6.0-rc.29` 是一个以 OpenWebUI 为控制面、DSH 为原生 Agent
界面与会话运行时、Terminals/OpenTerminal 为隔离执行边界的多租户 Harness。

当前 RC.29 预览发布在 [http://127.0.0.1:9900](http://127.0.0.1:9900)，原地复用
`wanglabai-rc13` 测试栈已恢复的数据库、Redis、工作区和状态卷。`0.5.10` 的生产镜像
与数据保持独立，预览发布不挂接生产数据卷；旧 RC 预览不再保留。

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
资源，而不是注册用户数。完整资源所有权、请求流程、路径与扩容约束见
[WANGH_NEXT_DEVELOPMENT_REPORT.md](WANGH_NEXT_DEVELOPMENT_REPORT.md)。

## 已移除的旧能力

旧 OpenWebUI Functions、Tools、Prompts、Skills、Retrieval、Pyodide、Code
Interpreter、浏览器直连 Terminal/Tool Server 管理入口已经移除或返回明确 `404`。
原生模型管理、对话文件夹、附件与兼容聊天/生图接口仍是产品依赖，不属于待删除
遗留。

WangH 公开 `Chat` 与 `Work` 两个内置模式；它们继续沿用 DSH 兼容 id `minimal` 与
`standard`，但界面不暴露这些内部名称、Cordis composition 或旧 Creator 术语。
两个模式都只默认启用 Shell、文件发现/读取、图片读取、Skill loader、时间上下文与
压缩等基础运行能力，这些能力不占用拓展菜单。`Chat` 提供默认关闭的 Search、Fetch
和 Code 拓展；`Work` 在此基础上再提供默认关闭的文档 Skill、后台任务、子代理、
工作流和用户询问。用户明确打开后 Agent 才能看到并调用对应 Tool 或 Skill。
`Custom` 不是 Skill，而是用户以 Chat 或 Work 为基础命名并保存的个人模式；它持久化
该用户选择的 Skill 与 Tool 组合。输入区拓展菜单直接读取当前 DSH Session 的原生
Tool 与 Skill 目录，菜单不生成未安装能力。管理员管理的模型是用户模型目录的唯一来源，模型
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

## 候选开发

```bash
npm install
npm run build
PYTHONPATH=backend .venv/bin/pytest -q backend/open_webui/test/unit
```

候选镜像、XFS project quota、滚动发布和浏览器验收步骤见
[wangh/deploy/candidate/README.md](wangh/deploy/candidate/README.md)。上游 DSH、
Terminals 与 OpenTerminal 必须通过 `wangh/deploy/sync-wangh-upstreams.py` 的锁定
版本和 overlay 流程更新，不能直接覆盖子目录。

完整版本记录见 [VERSION_NOTES.md](VERSION_NOTES.md)。
