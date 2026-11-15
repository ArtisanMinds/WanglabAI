# 2026-11-15 OpenWebUI 选择性同步

## 参考与边界

只读参考 `subproject/open-webui`，精确 HEAD 为 `b0e6098e940942281d9c83f3529ea117287a3a22`（2026-11-09）。接续 `2026-11-06-openwebui-upstream-sync.md` 的 `c38885a1a` 基线，筛查 auth、OAuth、socket、files 与前端公共工具的增量提交。这是选择性缺陷回移，不是完整版本升级。未导入上游 UI 或迁移链，未构建、部署、访问生产数据或用户聊天，未修改 New API。

## 已采用

`14c2cad84791580661d44bb6a5f10e09ba53aca5`：上游 MCP OAuth 刷新遇到临时故障时保留授权会话。本地没有相同的 OAuthClientManager，但登录 OAuthManager 有同一错误模式：内部捕获网络错误后返回 None，外层把持久化会话删除。按本地实现回移：

- token endpoint 返回 429/5xx，或出现 aiohttp 连接异常、超时，异常穿过 `_perform_token_refresh` 和 `_refresh_token`，由 `get_oauth_token` 返回 None，保留原会话以便下次重试。
- 将同一行为扩展到本地每次刷新先请求的 OpenID discovery：429/5xx 也保留授权。
- provider 明确拒绝的 400/401 仍按原行为删除；成功刷新仍保存新 token，保留原 refresh_token 的逻辑不变。
- 改动仅限 `backend/open_webui/utils/oauth.py` 和针对性测试，无数据库、认证 cookie 或角色语义变更。

## 筛选未采用

- `623257af766a2c57b620b96dc393a20bfa0b1751`：aiohttp BasicAuth 弃用替换需要新增版本才有的 encode_basic_auth；当前依赖声明仍支持旧 aiohttp，本轮不扩大依赖升级。
- `8957ac1397cec598836944657a1adc9d028b6c6f`：本地没有上游 MCP OAuthClientManager，该日志路径不存在。
- `de90e1305`、`a715f569d`、`d221a4f69`：本地已整体禁用 ydoc join/state/update 与 awareness，前次审计已记录，因此不引入 Notes 协作功能。
- `323f7353b`：聊天所有权性能变更依赖上游聊天表访问层，避免扩展到本地 DSH 与快照路径。
- `b13d02e09`：剪贴板 HTTP fallback 为另一独立前端工作项，本次未声称采用。
- 模型分组、provider、图标与 Terminal 集成由协调方及对应工作项负责，本文件不汇总其结果。

## 验证

`PYTHONPATH=/tmp/wanglab-test-deps:/tmp/wanglab-upstream-sync-deps:backend .venv/bin/python -m pytest -q backend/open_webui/test/unit/test_oauth_refresh.py`

**17 passed**。其中新增 12 项覆盖 discovery/token 两阶段的 400、401、429、500、503，以及连接故障、超时；已有 5 项覆盖 Basic/body 客户端认证和成功持久化。6 条 warning 来自现有 BasicAuth 弃用调用。

修改文件 `git diff --check` 通过。测试用本地 aiohttp 服务与 Mock OAuthSessions，不连接真实 OAuth provider 或数据库。

## 补充：审计正文敏感字段脱敏

采用 `a7e51207c01769eae2b1bfd88f9bd138832cc99d`（2026-11-04）。本地此前只在请求体匹配小写精确 `password`，响应体没有脱敏。现在共享 `redact_secrets` 用于请求体和响应体，忽略大小写，覆盖以 password/secret/token/key/authorization 结尾的字段及复数形式；支持字符串、字符串列表、转义引号和被正文捕获上限截断的未闭合值。保持上游匹配范围，没有修改审计开关、日志去向或采集范围，也没有读取实际日志。

新增 `test_audit_redaction.py` **18 passed**：10 种敏感字段、6 种列表/转义/截断输入、2 种通过真实 chunk capture 和 `_log_audit_entry` 的请求与响应脱敏。测试只用合成正文，写日志替换为 Mock。与 OAuth 测试合计 **35 passed**，`git diff --check` 通过。

环境缺少 asgiref，用 `uv pip install --target /tmp/wanglab-audit-sync-deps asgiref` 临时安装，没有修改项目依赖或虚拟环境。命令：

`PYTHONPATH=/tmp/wanglab-audit-sync-deps:/tmp/wanglab-test-deps:/tmp/wanglab-upstream-sync-deps:backend .venv/bin/python -m pytest -q backend/open_webui/test/unit/test_audit_redaction.py backend/open_webui/test/unit/test_oauth_refresh.py`
