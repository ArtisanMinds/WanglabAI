# iPhone 首次进入持续加载修复

## 可复现故障

WebKit 26.5 没有 `Symbol.dispose`、`Symbol.asyncDispose`。实际发货的
`UiWorkspaceService.watchEmbeddedNavigation()` 包含编译后的 `using draft`，
初始化会抛出 `Symbol.dispose is not defined.` 并发送 `ready: false`；
会话引用类还在类定义时使用相同的 disposal symbol。

启动路径另外直接使用 `Promise.withResolvers`、`AbortSignal.any`，模型列表使用
`Array.toSorted`，文件相关路径使用 `Set.intersection`。这些 API 在部分旧 Safari
中缺失，必须在应用模块及会话类求值之前准备好。

当前生产日志中，07:59 CST 一组 Firefox iOS UA 成功认证、获取静态资源，
随后 30 次 Remote 升级中有 28 次在 101–202 ms 内出现 `send-after-close`。
scope 和时间关联支持这是同一组连接，但日志没有首次关闭方和关闭原因，不能据此
断言全部连接失败都由上述兼容问题导致。没有从该窗口观察到旧 Safari UA。

## 实现

- 参考 OpenCode 的启动入口 polyfill 方式，复用已安装的 core-js 与 esbuild。
  `scripts/browser-compat-entry.js` 是唯一源入口，生成两份一致的现有 `loader.js`，
  包含 core-js MIT 许可；没有修改 `subproject`。
- 采用 core-js 的 Promise、Symbol、Array、Set 实现；集中补充缺失的
  `AbortSignal.any`，验证输入、保留首次取消原因并移除源监听。保留已有原生 API。
- WebUI 在模块启动前同步加载原有 loader。原路径的空脚本被公网缓存一年，
  因此增加 `?v=browser-compat-1`，让已有客户端重新获取。以后修改兼容入口时，
  应同步更新这个缓存版本。
- DSH HTML 代理将同一 loader 内联到原生引导之前，包括只读预览。
  复用现有 HTML 重写入口与进程缓存，不增加 iframe 请求或恢复等待。
- Vite 构建自动生成兼容资产；普通 Docker 构建也复制生成后的后端资产。
  构建产物和后端的 loader 必须一致，因为配置导入会从前端构建复制该文件。

## 验证

| 范围 | 结果 |
| --- | --- |
| Python HTML 注入和现有 RPC 传输回归 | 56 passed |
| Node 兼容 API、原生保留、重复执行、取消清理、disposal | 6 passed |
| WebKit 实际编译导航与会话引用 | 修复前复现失败；修复后原生和移除待补 API 两种场景均 ready，错误为空，草稿引用正确释放 |
| WebUI 前端构建 | passed，包含新缓存版本及同步 loader 顺序 |
| 隔离镜像核验 | 5,970 个文件哈希一致；实际 HTML 重写顺序、两份 loader、WebSocket 依赖检查通过 |
| 上线后匿名手机 WebKit | 390×844，正常及移除六个待补 API 两个场景均进入登录页，邮箱和密码可编辑、提交按钮可见、pageerror 为 0，loader 为 200 且内容非空 |
| 格式与空白检查 | passed |

隔离镜像最初的模块导入因空测试数据库没有 `config` 表失败；按现有单元测试的
临时表初始化方式重跑后通过。这是隔离检查准备问题，没有操作生产数据库。
本轮没有运行或宣称全量 GUI 通过；WebKit 验证不等同于真实 iPhone 硬件验收。

上线后的浏览器检查没有授权生产测试身份，因此只验证匿名登录页，未登录、未发起
模型或变更请求。宿主访问公网地址时，WebKit、直连 curl 和 openssl 都未完成 TLS
握手；相同域名/SNI 经 127.0.0.1 则证书校验与握手通过。上述两个 WebKit 场景
使用只读 CONNECT relay 连本机 nginx，保留公网 URL、Host、SNI，并明确保持
`ignoreHTTPSErrors=false`。这验证了当前服务的证书及浏览器启动，不等于外网手机
链路已经验收，公网直连检查仍单独保留失败记录。

## 上线

`0.8.0-20261016-025325` 已于 2026-10-16 11:00:50 CST 完成上线。
WebUI 镜像为
`sha256:50e1fd6fe250537dbe4b17f0c860eeb9faec32552c45309663e5d21608566c3f`。
公网和内网版本一致，公网新缓存地址返回正确 loader，HTML 启动顺序正确。
线上 5,970 个文件与冻结产物一致；四个 Worker 的容器、镜像、启动时间均保持，
快照中仍运行的 Executor 也保持原身份，持久挂载与内存配置一致。
没有迁移主对话或用户文件，没有修改模型配置或 `VERSION_NOTES.md`。

启动日志核对窗口为 11:00:39–11:04:53 CST：新 WebUI 458 次 HTTP 访问均为
200，没有 warning、error 或 4xx/5xx；四个旧 Worker 没有新增日志，五个固定服务
均 healthy，RestartCount 为 0。该窗口不代表长期运行或完整用户登录流程均已通过。

构建与部署证据：
`/home/wanglab/.cache/wanglabai/builds/0.8.0-20261016-025325/`。
启动前运行日志取证：
`/home/wanglab/.cache/wanglabai/investigations/20261016-iphone-loading/`。
最终部署核验和提交完整性记录保存在私有发布目录。
