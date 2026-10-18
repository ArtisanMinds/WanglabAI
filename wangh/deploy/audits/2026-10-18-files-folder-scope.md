# 2026-10-18 文件改动的文件夹范围与导航

起点为 `c2906cfa8e525424d08ab8e28c65a9347d4d3e3e`，线上为 `0.8.0-20261018-005538` revision2。本轮修正用户实际文件夹截图暴露的范围与展示问题，不把上一轮平铺 fixture 的结果当作真实文件夹验收。

## 原因与修复范围

Files 标题已经消费宿主文件夹名称，改动记录却只依据原生 Session cwd 与已加载目录缓存生成标签。会话移入文件夹后，原生执行 cwd 保持不变，当前文件管理根目录可能不同；因此使用 cwd 相对化会泄漏 `.folders/<UUID>` 前的绝对目录，通用“共享文件”也不能代替实际文件夹名称。比较面板的自由路径输入和 datalist 又直接显示了这些原始地址。

修复继续使用现有 workspace binding 与同源 folder catalog，不另加请求、加载器或轮询。宿主已确认的当前文件夹根目录与原生 cwd 分别保存；省略根目录的重命名消息只能保留同一会话/文件夹范围内已确认的根，不能继承另一文件夹的根。展示路径使用当前文件夹名称及相对目录；实际读写地址保留原值。比较选项只来自已确认的当前文件夹根及现有目录树中的授权别名，未知历史地址不自动成为可比较文件。

改动视图继续位于 Files 面板内部。改动记录、比较文件和最右侧“返回”共用一行；再次点击 Files 的改动图标返回原文件树。文件选择复用现有 Menu、Button、PathLabel 与主题样式，不新建另一套选择控件。保留取消按钮防止表单二次提交的 `preventDefault()`，保留 Enter 提交和请求取消后的旧结果隔离。

## 点击加载链路及已有测量的边界

新建或历史点击先由 OpenWebUI 解析目标，与 SvelteKit 路由更新并行；历史入口使用宿主签发的原生会话地址。常驻 iframe 复用，`DshSurface.rebind` 使用已有 binding，必要时读取一次 workspace metadata，再把目标发送给 DSH。DSH 验证宿主、会话和连接 generation，读取第一份有界历史窗口及必要投影；新草稿还须确认创建成功。客户端安装首份状态后回传 ACK，宿主移除遮罩，React 再挂载消息、输入框并渲染 Markdown、公式与代码。文件准备单独后台执行，同会话仅更换文件夹 metadata 的路径无需重建对话。

冷进入还包括脚本、插件和渲染器初始化；热切换复用页面与模型目录。上一轮隔离镜像中历史首份 snapshot 通常为几十毫秒，但中长历史在浏览器 4 倍 CPU 降速下，ACK 后仍有约 595–699ms 才可交互。删除全局代码高亮预热改善空白冷入口，同时把首次高亮初始化移到首次显示代码，不能声明含代码历史整体提速。本轮仅改 Files 范围与交互，未重新计时，也不把 HTTP 200 或日志时间间隔当作请求耗时。

## 本轮验证与发布

产品代码首次冻结于 UTC 07:03:36，共 14 项 Files 产品/测试/README 路径，Root 与独立审查各自确认全部 SHA256 匹配。独立审查发现并修复了命名文件夹切回默认目录时误信旧 cwd 的边界：默认目录也须依当前树的具体文件/目录别名确认归属，旧文件夹历史不能被自动加入比较。比较选框为空时使用展开文件所在目录的行动提示，不展示内部加载说明。

Files 最终聚焦检查为 15 个文件、142 项通过，包级 TypeScript、引用包的测试窄配置 noEmit、定向 lint、locale gate 和 README 配对通过。定向 lint 沿用记录的既有 FilesBody guard 诊断排除范围，未把整包 lint 声称为通过。两次早期测试窄配置因旧声明及混合客户端/宿主架构失败，修正检查配置并使用现有 package references 后通过，产品源码未为绕过这些失败而改写。Root 另执行后端比较授权/越界/取消 3 项，以及移动文件夹与命名/默认目录边界 4 项，全部通过。

Root 在第一次冻结后执行完整客户端/宿主 GUI 单元目录：`node node_modules/vitest/vitest.mjs run packages/client packages/host --maxWorkers=2 --reporter=dot`，635 个文件全部通过、10,311 项通过、1 项跳过，耗时 324.66 秒；`tsc --project tsconfig.client.json --noEmit` 也通过。原始日志与 exit 状态保存在新发布目录的 `root-test-gui.log`、`root-client-typecheck.log` 和 `root-checks.json`。这是修订前的结果，不能替代下述真实页面失败修正后的检查。

新验收必须使用真实宿主文件夹 metadata、不同于文件夹根目录的原生 cwd、另一个文件夹的文件及正常重命名 API，覆盖实际比较地址与展示路径、同排最右返回、图标切换、取消不重发、Enter、电脑/手机和双语明暗主题。隔离数据与生产数据分开，持久会话、上传、文件夹及现有 Executor 不在清理范围。

隔离 fixture 首次证明步骤存在一项错误假设：普通 `{name}` 新建文件夹也会由现有 `FolderTable.insert_new_folder` 自动保存 `meta.workspace_root` 与 label，宿主实际 catalog 因此包含 root。旧 helper 把正常字段误判为注入，修正为核对服务端真实 metadata 与独立 workspace binding 一致，保留首次失败记录。验收不删除 metadata 或注入消息以制造省略 root 的场景；对应发布检查改为验证实际初始 catalog，省略 root 的即时重命名分支仅有本轮组件单元测试覆盖，不能声称实际浏览器也测到了这个分支。

## 候选构建

新发布目录为 `/home/wanglab/.cache/wanglabai/builds/0.8.0-20261018-145145/`。Files emit 与 tsdown 通过，WebUI 为新统一发布 ID 运行既有 metadata 构建；没有仅改 JSON 而保留旧编译 ID。候选 WebUI 为 `sha256:2920e69c83ca457ea3f0b4be7187c8b24e34c8bc12a5470f52da395aefae8713`，Worker 为 `sha256:7ecb709ff4b3db248e4e9bab22d2244d1f4c736ec3862939f5a457638b41ee10`。与上个已发布 Worker 相比，仅 26 份 Files 动态产物变化，229 份静态 DSH shell 文件及其他运行时保持原字节；WebUI 保留 1,585 份旧 immutable 资产。

两角色完整产物哈希、iframe loader 顺序、84 项 client artifacts、73 项 factory/request 注册和 9 项无网络 Worker smoke 检查通过。19,821 份冻结产品输入无漂移。Root 另核对实际镜像 ID、compose 挂载/环境保留与 Worker 覆盖范围。Executor 不重建，候选生产 compose 仅更换五个 WebUI/Worker image 字段。实际 GUI、激活与清理结果待完成后追加。

## 真实页面发现及第二次冻结

首次实际页面验收没有通过：Files 已列出三个真实文件，但标题为 Default workspace。被动 document-start 消息观察和 React 状态读取确认，初始 binding 的三个目录、patent 名称、选中文件夹、Session key 和根目录均正确；随后宿主传来同源 parent、同一 Session 的 `folders=[]` catalog。旧消费者把 label 清为 null，但保留正确的 folderId/root，所以并非测试未选择文件夹，也不是原生会话键错配。没有改写 binding、回放事件、注入响应或放宽名称断言来绕过失败。

修订只改变 `workspace-labels.ts` 的一处行为：当前 chat/folder 范围不变且仍选择命名文件夹时，不完整 catalog 保留已确认名称；正常重命名仍更新，明确切回默认目录或新范围则清空。新增回归在修复前失败、修复后通过，相关两份文件共 32 项通过，源码/测试 noEmit、定向 lint 和 README 配对通过。另两份测试和三份 README 配对文件是本次修订的其余路径，只有一份产品源码改变行为。

修订最终冻结于 UTC 07:23:17，Root 确认 14/14 哈希匹配，与首次冻结精确差异为六个文件，其余 19,815 份冻结输入保持原字节。首次候选镜像、清单、产物及失败报告完整保存在 `revision1/` 和实际 GUI attempt1 证据。第二次仅重新 emit/bundle Files 和构建 Worker，WebUI 保留同一实际 metadata 镜像，未无故再次构建；最终 Worker 为 `sha256:7e9771a52780b385b4f28ff8469694dcc810add5082a03eb19e6ef8f36e5892c`。全包哈希、loader、注册及 smoke 再次通过。最终完整单元与页面验收结果在完成后追加。

第二次修订的完整客户端/宿主 GUI 单元目录为 635 个文件通过、10,312 项通过、1 项跳过，耗时 322.07 秒；聚合客户端 noEmit 通过。新构建的 web replay 仍在 `agent-preset-selection.e2e.ts:255` 失败：上游断言 Standard mode，而本地已有 Work/Chat。该问题与前一发布相同；未为了测试改回产品名称，其余 172 个 web 文件未执行，不能声称完整 web 验收通过。

第二次实际页面验收已通过桌面明暗主题的同排导航、最右返回、原文件树 DOM 保留、菜单跟随窗口变化、Escape/外部点击关闭、真实文件读取比较、取消只发出一次请求并中止、Enter 提交，以及宿主正常文件夹重命名后同一 iframe 即时更新。手机端仍有真实失败：宿主从 390px 调窄后 iframe 为 360px，公共 Menu 的 360px 卡片受 12px 定位边距约束，实际 left=-12，造成左侧裁切。失败截图、完整坐标和两次未完成 GUI 报告保留，未放宽断言或更换响应绕过。此处需要 Files 消费者使用已有 listClassName 配置约束卡片宽度；公共定位与静态组件保持原实现，最终镜像及手机复验结果在完成后追加。

第三次修订只增加 `Menu.listClassName={css.fileMenu}` 与 `.fileMenu { max-width: min(360px, calc(100vw - 24px)); }` 两行，使用公共 Menu 已有的 portal 样式入口。选择、授权路径、取消与提交逻辑均不变。菜单 8 项聚焦测试、源码及测试 noEmit、定向 lint、CSS module 解析（0 警告）和差异检查通过。UTC 07:38:05 冻结的 14/14 哈希由 Root 与独立审查分别核对，精确两文件变化，其余 19,819 份冻结输入不变；独立审查无阻断项。Root 已授权仅重建 Worker 并重跑最终实际 GUI，完整 10,312 项单元结果属于此两行宽度修正前的第二次冻结，未改写成最终修订的新执行结果。

## 最终页面验收

第三次仅重新构建 Files Worker，最终 Worker 为 `sha256:18bb88f075f989d7ca3667a3a1a69243695f36b22b0649ee1325eeda26d953e4`，WebUI 仍为本轮实际编译的 `sha256:2920e69c83ca457ea3f0b4be7187c8b24e34c8bc12a5470f52da395aefae8713`。Files emit/bundle、Files 之外字节保留检查、镜像构建、全产物哈希、loader 及 module roster/Worker smoke 全部 exit 0。

同一隔离 fixture 仅替换 Worker，原生 Session、cwd、不同于 cwd 的命名文件夹根、identity 与三个本目录/一个外目录的真实文件均保留，没有重新 seed。最终实际 GUI 的四组场景全部通过：1440px 英文明/暗、390px 简体中文明/暗；还对菜单打开后的 390→360px 实际 viewport resize 做严格检查，结果 left=12、width=336、right=348，不再裁切。每组均验证当前文件夹相对路径、外目录文件不可选、真实 +1/−1 比较、取消仅一次请求并中止且不回填旧结果、Enter 提交、菜单 Escape/外部关闭、图标/返回恢复同一文件树 DOM，以及同排导航和返回右侧 8px 间距；页面错误与模型调用均为零。英文明色另使用正常宿主 Edit Folder 流程重命名并恢复，整个过程保持同一 iframe 文档。

改动历史是明确的测试 localStorage 记录，真实文件列表、比较读取、宿主目录与重命名 API 没有响应替换。Root 直接读取最终报告并查看六张关键截图；未将人工历史记录称为真实模型编辑。最终报告位于 `/home/wanglab/.cache/wanglabai/investigations/20261018-files-successor/gui/actual-145145-revision3-attempt1/report.json`。本轮没有新计时测量，加载链路与未消除的渲染成本仍按前述边界报告。

## 发布与清理

Root 实审后 29 项发布要求均满足，按用户已有的立即发布授权激活，无闲置等待。公网 `https://seuai.chat/api/version` 与本机接口均确认为 `0.8.0-20261018-145145`。WebUI 和四个 Worker 全部 healthy，生产打包文件哈希与候选一致；生产 compose 仅五个 image 字段更新，挂载、环境、内存配置与 Executor 镜像保持一致。切换前的两个运行中生产 Executor 均保留相同容器、镜像及启动时间。

启动窗口 UTC 07:48:56–07:49:39 的有限日志抽查中，五个服务均为 0 次重启、无 OOM，采集日志未匹配 ERROR/FATAL、ASGI 异常、超时或重连；WebUI 记录的 258 次 HTTP 请求均为 200。Worker 该窗口 stdout 为零，不能据此声称所有内部运行日志或之后的业务请求也无错误；此处也不把 200 状态当作延迟测量。

已按隔离 namespace 清理测试服务、网络与一个测试 Executor，剩余测试容器为零；测试报告与少量私有证据保留。仅删除两个没有标签、没有任何容器引用的失败候选 Worker 镜像：revision1 `7ecb709f…` 与 revision2 `7e9771a5…`。当前生产镜像、上一份生产回滚镜像、主对话、用户上传、文件夹、挂载与生产 Executor 不在清理范围，没有执行全局 prune 或删除 volume。

最终本地提交仅包含 14 项 Files 路径、本审计与生产 compose；详细提交信息记录修复及验证边界，不推送远端。
