# 2026-11-06 OpenWebUI 上游安全与稳定性同步

本轮比较只读参考仓库与当前工作树，按提交读取实现后在本地文件中改写；运行时、构建和测试均不引用参考目录。没有修改参考仓库、VERSION_NOTES.md、锁文件或依赖声明，没有构建、部署，也没有调用付费模型。chats.py 与 middleware.py 起初只给出补丁建议，协调方确认后已按最小范围合入，见“第二批”。

## 基线与范围

| 项目 | 值 |
| --- | --- |
| 本地版本 | package.json 0.8.1（WangH 版本号，与上游版本号无对应关系） |
| 本地与上游的分叉点 | `git merge-base HEAD official/main` = c6a1469fa（2026-03-08），该提交的上游 package.json 为 0.8.10 |
| 参考 HEAD | c38885a1a / 0.13.0（2026-11-03） |
| 区间规模 | c6a1469fa..c38885a1a 共 4,486 个非合并提交 |
| 此前已选择性回移 | c92bc089b（10-15）；ae6793dd4、fd47370e8、ba0b2169e（10-17）；dd6720c52、1d5373066（11-05）。aa1326eae 已在 middleware.py；fa09d7464、47934d1cc 已判定不适用 |

4,486 个提交不能逐个移植。本轮的筛选方法：

1. CHANGELOG 0.8.11–0.13.0 中的安全条目。0.11.x 之后多数安全修复不进入 CHANGELOG，因此再做下面三项。
2. 提交标题关键词：安全、权限、SSRF、XSS、traversal、bypass 共 118 条；socket、redis、worker 共 40 条；share 与数据丢失约 80 条；chat、list、file 相关 perf 约 60 条。
3. 上游有多项安全修复以 `refac` 标题提交（例如 c0385f60b、3107a5363）。逐个检查触及 auth、users、files、chats、socket、oauth、access_control 的 `refac` 提交，筛出新增访问判断的 diff 并阅读。
4. 依赖：逐项比较 backend/requirements.txt 与上游，以及 package.json 中与安全有关的前端包。

本地已删除上游的 retrieval、knowledge、notes、channels、ollama、images、audio、memories、calendar 等模块，聊天主链路由 DSH 承担。下文所说的“不适用”均已核对本地确实没有对应入口，并非只看文件名。

## 本次回移

| 上游提交 | 本地文件 | 行为 |
| --- | --- | --- |
| d2e62db69 | utils/rate_limit.py、routers/auths.py | 登录限流器原先在模块导入时持有同步 redis 客户端，每次登录在事件循环线程上做阻塞往返（生产设置了 REDIS_URL，8 个 worker 都受影响）。现改为每次请求传入 `app.state.redis`（异步客户端，REDIS_URL 或 WEBSOCKET_REDIS_URL）；内存后备改为按 bucket 存储并逐实例保存，未认证请求体中的邮箱不再永久留在内存里。限流参数仍为 15 次/180 秒 |
| bd8aa3b6a | routers/auths.py `update_password` | 本地改密码路径完全没有校验新密码；现对 `new_password` 执行 `validate_password`。超过 72 字节的新密码也会得到 400，此前在 bcrypt 处变成 500 |
| 386ac9581 | socket/main.py `get_event_call` | `session_id` 来自客户端（main.py 的 `form_data.pop("session_id")`）。原代码只检查该 session 是否在线，用户可以把 execute/input 事件投递到他人的浏览器 socket；现在要求 `SESSION_POOL[sid].id == user_id` |
| 977d638af | socket/main.py `disconnect_user_sessions`；routers/users.py 修改角色与删除用户 | 角色变化或删除用户后断开该用户全部 socket，客户端重连时经 `get_verified_user_by_token` 重新认证，`pending` 账户被拒。Redis manager 会把断开广播到所有 worker |
| 7778d7036 | utils/redis.py | 实测本地 `from_url` 创建的连接重试次数为 0，Redis 重启后最初几个请求直接 500。现对 URL 方式的同步与异步客户端设置一次 NoBackoff 重试，只针对 ConnectionError，超时仍立即失败 |
| 71d6212ab | utils/redis.py | 异步 Sentinel 迭代器的重试等待由 `time.sleep` 改为 `await asyncio.sleep`。生产不使用 Sentinel，此项属于防御性修复 |
| 02b2a391e，并参考 e7ba8978c | utils/validate.py 新增 `assert_public_http_url`；utils/webhook.py | 用户可以在通知设置中填写任意 webhook URL，服务器会 POST 过去，包括 redis、postgres、Executor 等内网地址。现在要求 http(s)、不含 `\`、制表符、换行等易造成解析歧义的字符、所有解析地址均为公网（含 IPv4-mapped IPv6 与 100.64/10），并关闭重定向 |
| 435efa31c、d07fd7d6d、5dcca59ae，及上游当前的 MIME 白名单 | utils/oauth.py `_process_picture_url` | OAuth 头像 URL 走同一公网校验并关闭重定向。MIME 改由响应 Content-Type 判断，且必须在 PNG/JPEG/GIF/WebP 白名单内；此前按 URL 扩展名猜测，`.svg` 会被存成 `data:image/svg+xml` |
| 69b3ec351 | routers/scim.py | SCIM bearer token 改用 `hmac.compare_digest`，并先编码为 UTF-8，非 ASCII 输入不会引发 TypeError |
| fb5ef978b | routers/auths.py `token_exchange` | OAuth token exchange 与浏览器 OAuth 回调使用同一个 `OAUTH_ALLOWED_DOMAINS` 白名单。该端点默认关闭，生产也未启用 |
| 5278eb906 | src/lib/utils/index.ts `createInlineOnlyVegaLoader` | MarkdownTokens → CodeBlock 渲染的 vega/vega-lite 图表（包括分享页 ConversationSnapshot 与文件预览）禁止 `data.url` 外部加载；image href 只允许 `data:` 与同源，用浏览器 URL 解析器判断，可以挡住制表符前缀、`/\host` 等写法 |

与上游有意不同的地方：

- 管理员在系统设置中配置的 `WEBHOOK_URL`（注册通知；auths.py 与 oauth.py 两处调用）传入 `allow_private=True`，保留原有行为，可以指向内网服务，重定向也不变。上游对它同样做公网校验，这里不采用，避免已有的内网通知失效。只有用户自填的 webhook 受限。
- 上游的 `validate_url` 位于本地已删除的 retrieval 模块。本地新写一个异步小函数，使用 `loop.getaddrinfo`，不阻塞事件循环。它在发请求前解析并校验地址，aiohttp 发请求时还会再解析一次，因此仍有很短的 DNS rebinding 窗口；关闭重定向后，这是剩下的已知限制。上游另有一个在连接层固定 IP 的 SSRF-safe session，本轮没有引入，因为它要替换 aiohttp connector，也会影响 trust_env 代理。

## 已有等价实现，不重复修改

| 上游 | 本地现状 |
| --- | --- |
| f517cc717 WebSocket 角色门 | `get_verified_user_by_token` 已检查 `VERIFIED_USER_ROLES`，connect 与 user-join 都使用它 |
| 263e56e27 / 5586964bb 清理任务在 Redis 出错后仍存活 | `_periodic_pool_cleanup` 已用 try/except 包住获取锁、续期与扫描 |
| 66126f386 CVE-2026-48710 BadHost | auth.py 与 main.py 已使用 `request.scope["path"]` |
| b0fa4384e cache 目录同名前缀穿越 | `serve_cache_file` 已用 `abspath + os.sep` 判断 |
| bc600d3f0 KaTeX 失败回退 XSS | KatexRenderer 已 `escapeHtml` |
| bf6325ff3 Mermaid SVG XSS | CodeBlock 唯一的输出处 SVGPanZoom 已用 `DOMPurify.sanitize(svg, {USE_PROFILES: svg})` |
| f5f4b5895 模型头像 SVG XSS | `_profile_image_response` 只放行 4 种栅格 MIME，并带 nosniff |
| fc9ad7516 的 main.py 部分、c882222f6 | chat_completion 的所有权检查、`verify_chat_ownership`、tasks 列表与停止均已区分 `ENABLE_ADMIN_CHAT_ACCESS`；本地没有 `/api/chat/completed`、`/api/chat/actions` |
| 2690d04ca 管理员删除他人聊天时清理孤立标签 | 已按 `chat.user_id` 清理 |
| ffe21bef8 删除时清理分享 | `_delete_chat_rows` 一并删除 `shared-{id}` 行 |
| 65a5fad7b 终端预览 iframe 的 allow-same-origin | 本地没有 FileNav；分享页与管理员快照都传入 `allowInteractiveEmbeds={false}` |
| c92bc089b、ae6793dd4 | 此前已回移 |

## 不适用

- c0385f60b、471988110 的 bypass_filter / bypass_system_prompt 查询参数：本地 `routers/openai.generate_chat_completion` 不是路由，`/api/v1/responses` 与 `/api/v1/messages` 都经由 chat_completion 和 `check_model_access`。
- 4498c21f4、e790e7be7、a2a9a3a42、dc4924b66：本地没有 Ollama 路由、Azure deployment 路径或 arena fallback。
- f9d38a073、035477591、b40b6fd69、05098d25a、5f3a628a8：本地 `routers/terminals.py` 只是内部 helper，按精确白名单 `ALLOWED_WORKSPACE_PATHS` 匹配路径，没有终端 WebSocket 路由。
- 854440f70、885454150、d11e06f1b、e3e4bd87d、01198eaee、de8ea08f5、7ef0530b2：属于 retrieval 的网页抓取或图片 URL 抓取，本地没有这些模块。现有的图片下载（`utils/files.py`、`utils/credit/utils.py`）已经关闭重定向并检查地址。
- 3107a5363、f21eadbc1 的 note 文档授权：本地没有 notes。ydoc 事件已在第二批中整体拒绝。
- 0d1766053 / 1a74a9f46：本地 socket 没有 `redis_room_channels.py`。
- c3fbf3638（中文标点被 ftfy 改写）：本地不使用 ftfy。
- 5eab125f1 placeholder 中模型描述的 DOMPurify：本地 `Placeholder.svelte`、`ChatPlaceholder.svelte`（经 `Messages.svelte`）都没有被任何组件导入，属于死代码；Tooltip 本身已调用 DOMPurify。

## 评估后不采用

| 上游 | 原因 |
| --- | --- |
| 3c67774eb `/user/settings/update` 要求 settings.interface | 本地设置中保存模型偏好、DSH 界面状态等普通个人数据，加门会使无该权限的用户无法保存模型选择，也没有提升权限的风险 |
| bb66d435b GET/DELETE `/api_key` 要求 features.api_keys | 使用 key 时 `get_current_user_by_api_key` 已检查权限。对 DELETE 加门反而使失去权限的用户无法撤销自己的 key |
| 3df485582 skill ID 必须是 slug | 本地没有上游的 Skills 编辑器前端，ID 不进入文件路径，只影响可达性 |
| 21e390561 改密码后吊销其他会话 | 本地只有按 jti 的吊销记录。要实现需新增按用户的吊销标记并在 `is_valid_token` 中比较 iat，属于认证语义变更，并会让所有设备被迫退出，留作单独工作项 |
| ac8af4996 `group_member(user_id, group_id)` 索引 | 需要 Alembic 迁移，其他工作项正在新增迁移头（d9e0f1a2b3c4、e0f1a2b3c4d5）；本地组规模小，收益有限 |
| af629177f features.webhooks 权限 | 本地没有该权限项，改为在 middleware.py 两处发送点检查 `ENABLE_USER_WEBHOOKS`（见第二批） |
| 9ccda6715 clone/branch 要求 chat.import | 本地 clone 与 branch 只允许操作自己的聊天 |
| 49b25506d、ce22e0bb1、81fe43f21、2e4c23280、54f06d8c5 等聊天模型性能项 | 集中在 models/chats.py 与 middleware.py（其他工作项负责），而且依赖上游的消息表结构。本地 DSH 正文不走这些写路径 |
| 0.12–0.13 的 SharedChats/AccessGrants 系列（df5fc0c14、cde21b9f6、315566064 等） | 本地分享是快照行（`shared-{chat_id}`）加资产校验，没有 access_grants 分享模型 |
| 3bba1c227 IFRAME_CSP、f246a6681 等安全头扩展 | 新配置功能，不是缺陷修复 |
| 1d6735ff0、52145eede 等 orjson | 本地没有启用 orjson 编解码 |

## 第二批：协调方确认后在共享文件中完成的修改

routers/chats.py 与 utils/middleware.py 有其他工作项在同时修改。修改前先看了两个文件的 `git diff`，确认他们的改动（chats.py 的 PurePosixPath 导入、clone 时的 folder_id、`update_chat_folder_id_by_id`；middleware.py 的 `response.incomplete`）与目标行不重叠。本轮只改下列分支，没有回退或重新格式化任何他人内容。

### routers/chats.py：`ENABLE_ADMIN_CHAT_ACCESS=False` 时管理员仍可访问他人聊天（上游 fc9ad7516）

生产配置为 `ENABLE_ADMIN_CHAT_ACCESS=False`。原来以下四处只判断 `role == "admin"`，管理员仍能通过直接调用 API 读取或改动他人聊天。其中 `clone/shared` 最严重：管理员用对方的**聊天 ID**（不是 share ID）就能把任意用户的整段对话复制进自己账户。

| 端点 | 修改后 |
| --- | --- |
| `update_chat_message_by_id`、`send_chat_message_event_by_id` | 非所有者需要 `role == "admin" and ENABLE_ADMIN_CHAT_ACCESS`，否则返回 401 |
| `delete_chat_by_id` | 开关关闭时，管理员进入普通用户分支：需要 chat.delete，并按 `user_id` 只能删除自己的聊天 |
| `clone_shared_chat_by_id` | 先按 share ID 查找；查不到时，只有开关打开的管理员才按聊天 ID 查找（同上游 cde21b9f6 的顺序） |

只收紧“管理员操作他人聊天”这一分支。所有者自己的调用、管理员操作自己的聊天、“最新一轮始终可编辑”的规则以及 DSH 编辑路由都不变，也没有引入 chat.edit 权限。这两条消息路由对 DSH 聊天本来就由 `_reject_legacy_dsh_operation` 拒绝，DSH 编辑走自己的路由。`get_shared_chat_by_id` 原已按开关区分，没有修改。

### utils/middleware.py：关闭 `ENABLE_USER_WEBHOOKS` 后用户 webhook 仍会发送

设置页按 `features.enable_user_webhooks` 隐藏输入框，但非流式和流式两处发送点不检查开关，管理员关闭开关后，用户以前填写的 URL 仍会被调用。现在两处都要求 `request.app.state.config.ENABLE_USER_WEBHOOKS` 为真，才读取用户 URL。`post_webhook` 中的公网校验照常生效。

### socket/main.py：拒绝 ydoc 协作文档事件

原来 `ydoc:document:join/state/update` 与 `ydoc:awareness:update` 对任意已认证用户开放：任何 document_id 都可以加入、读取和追加，更新没有大小或数量上限，写入共享 Redis。WangH 前端没有组件设置 RichTextInput 的 `collaboration`。现增加 `YDOC_COLLABORATION_ENABLED = False`，这四个处理函数在读取 session 之前直接返回，不进入房间、不读写 YdocManager、不发送事件。`leave` 与 disconnect 的清理逻辑保留。以后如需协作文档，应先补上按文档授权和大小上限，再打开该常量。

## 遗留风险与跟进

- disconnect 仍会调用 `remove_user_from_all_documents`，它会对 ydoc 前缀做一次 `scan_iter`。join 被拒后不会再产生新键，因此只剩一次空扫描的开销，没有修改。
- 改密码后吊销其他会话：见上表，需要单独设计。
- 头像与 webhook 的 DNS rebinding 窗口：见“与上游有意不同的地方”。

## 依赖安全升级（需要网络与锁文件，本轮未修改）

| 包 | 本地 | 上游 | 依据 |
| --- | --- | --- | --- |
| python-multipart | 0.0.22 | 0.0.32 | 0.11.0 CHANGELOG #26991：表单与上传解析的安全公告 |
| aiohttp（连带 yarl） | 3.13.2 | 3.14.5 | a6cf0b23a / 08972e565：3.14.3、3.14.4 安全版本（Secure cookie、取消上传后的连接复用等）。注意本地注释“3.13.3 broken” |
| Brotli / brotlicffi | Brotli==1.1.0（requirements.txt 第 24 行，uv.lock 相同）；无 brotlicffi | 1.2.1 / 1.2.1.0 | 12585a385：CVE-2026-111497 解码器缺陷，provider 返回的 brotli 响应会被自动解码 |
| Pillow | 12.1.1 | 13.0.0 | 4bf37fd66、08972e565：JPEG/TIFF/GIF/BMP 解码器修复。需先确认 pillow-heif 1.8.0 兼容 |
| DOMPurify（前端） | 3.2.6 | ^3.4.17 | 61653e969。它是本地 Markdown、Tooltip 与 SVG 的唯一净化器，优先升级 |
| mermaid（前端） | 11.10.1 | ^11.17.2 | 上游 f5700886b 跟进升级。本地使用 `securityLevel: 'loose'`，输出由 DOMPurify 兜底 |
| authlib / PyJWT / requests | 1.6.9 / 2.11.0 / 2.32.5 | 1.7.2 / 2.13.0 / 2.34.2 | 常规补丁升级。authlib 1.7 需同时核对 4f823774a 的 joserfc 迁移 |
| pycrdt | 0.12.47 | 0.14.8 | 只用于上述 ydoc。如果 ydoc 被关闭，可以不升级 |
| uvicorn | 0.41.0 | 0.54.0 | **不建议跟随**：本地为保留 websockets 15.0.1 的 drain lock 有意固定（10-15 审计），需单独回归 |

前端 socket.io-client 4.8.3、undici 7.28.0、uuid 11.1.1 已与上游 877221c11 一致。pypdf 不在本地依赖中。

## 验证

后端测试缺少 fakeredis，现有 test_socket_redis_cleanup.py 还需要 lupa 支持 Lua。两者都用 `uv pip install --target /tmp/wanglab-upstream-sync-deps "fakeredis[lua]"` 装入临时目录，并沿用 11-05 审计的 `/tmp/wanglab-upstream-telemetry-deps`。没有修改 .venv。

    export PYTHONPATH=/tmp/wanglab-upstream-sync-deps:/tmp/wanglab-upstream-telemetry-deps:$PWD/backend
    .venv/bin/python -m pytest -q backend/open_webui/test/unit/test_upstream_security_sync.py

新增 test_upstream_security_sync.py **43 passed**。覆盖内容：多 worker 共享 Redis 预算、Redis 故障时回退到内存、过期 key 剪枝、实例间隔离；改密码校验新密码；19 种内网或畸形 URL 被拒、多 A 记录中混入私网地址、无法解析的主机；用户 webhook 不发往内网且关闭重定向，管理员 webhook 例外；OAuth 头像拒绝内网 URL 和 SVG，接受 PNG；event caller 拒绝他人 session；按用户断开 socket 及其异常容忍；删除用户时调用断开；同步与异步 URL 客户端的重试次数为 1；Sentinel 异步路径不阻塞；SCIM 正确与错误 token（含中文）。

反向核对：把 9 个被修改的后端模块换成 HEAD 版本（放在 mktemp 临时副本中，新 validate.py 保留以便导入），同一测试文件得到 **19 failed, 23 passed**。失败项正是依赖本次修复的用例；通过项为新 URL 校验函数本身的用例。

与修改模块相关的现有测试一并运行：

    .venv/bin/python -m pytest -q backend/open_webui/test/unit/{test_upstream_security_sync,test_socket_redis_cleanup,test_auth_token_revocation,test_oauth_refresh,test_model_preference_reset,test_admin_chat_inspection,test_native_chat_sharing,test_user_memory,test_harness_flash_child_route}.py

结果 **203 passed**（其中新增 43 项），4 个 warning 为既有 JWT 测试密钥长度提示。

第二批（chats.py、middleware.py、ydoc）按协调方要求在 backend/ 下运行，依赖目录为 `/tmp/wanglab-test-deps`。该目录没有 fakeredis，因此追加本轮的 `/tmp/wanglab-upstream-sync-deps`：

    cd backend
    PYTHONPATH=/tmp/wanglab-test-deps:/tmp/wanglab-upstream-sync-deps:.. ../.venv/bin/python -m pytest -q open_webui/test/unit/test_upstream_security_sync.py

结果 **61 passed**，比第一批多 18 项。新增项覆盖：两条消息路由在开关关闭时拒绝管理员操作他人聊天；所有者、管理员自己的聊天、开关打开的管理员三种情况都能通过权限判断；删除在开关关闭时按 `user_id` 限定，开关打开时不限定；clone/shared 在开关关闭时不按聊天 ID 查找，按 share ID 克隆对普通用户和管理员都保持可用；两处 webhook 发送点都检查 `ENABLE_USER_WEBHOOKS`（检查源码，因为完整的响应处理函数无法单独调用）；四个 ydoc 事件不进入房间、不读写 YdocManager、不发送事件。

反向核对：在新的 mktemp 副本中只撤销第二批的三处修改（ydoc 常量改回 True），同一文件得到 **10 failed, 51 passed**，失败项正是这 10 个针对性用例。

扩大到所有引用 chats、socket、middleware、webhook 的现有单元测试（共 24 个文件，包括 test_chat_sharing、test_chat_legacy_guard、test_native_chat_sharing、test_dsh_rpc_transport、test_responses_streaming_event 等）：**565 passed**，34 个 warning 均为既有提示。

前端：

- `npx vitest run src/lib/utils/vegaLoader.test.ts`：**8 passed**。用真实 vega 6.2.0 验证拒绝 data load；拒绝 5 种跨源 href（含制表符前缀、`/\host`、同主机不同协议）；保留 data: 与同源图片；内联数据图表照常渲染，远程 URL 数据集为空。
- `npx vitest run src/lib/utils`：**19 files / 182 passed**。
- `tsc --noEmit` 对 src/lib/utils/index.ts 报出的错误都在既有行（253、682、720、915 等），新代码所在的 1340–1400 行没有错误。

所有修改文件与两个新测试 `git diff --check` 通过。对全部修改文件执行 `grep -n subproject` 没有匹配，代码与测试都不引用参考目录。没有运行 GUI、端到端或全量后端测试。

## 本轮修改的文件

- backend/open_webui/utils/rate_limit.py、utils/redis.py、utils/validate.py、utils/webhook.py、utils/oauth.py
- backend/open_webui/socket/main.py（event caller、断开会话、ydoc 拒绝）
- backend/open_webui/routers/chats.py 四处管理员分支、backend/open_webui/utils/middleware.py 两处 webhook 条件（仅这些行；文件中其他差异属于其他工作项）
- backend/open_webui/routers/auths.py、routers/users.py、routers/scim.py
- backend/open_webui/test/unit/test_upstream_security_sync.py（新增）
- src/lib/utils/index.ts、src/lib/utils/vegaLoader.test.ts（新增）
- 本报告
