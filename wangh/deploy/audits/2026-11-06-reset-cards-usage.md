# 重置卡、设定到期日与按周期用量分析（0.9.0）

本次改动没有构建、部署或重启服务，没有调用付费模型，也没有连接生产数据库。本文按协调方的最终合并规格重写，取代此前所有关于重置卡和到期日的版本：

- 重置卡是**一个计数器**，所有卡都在**本期结束**（下次 06:00 更新）时失效，管理员不能设定卡的到期时间；
- "分组"指 `user.user_tags`，**不是**权限组；
- 管理订阅新增"设定到期日"。

上一版的卡批次设计（`reset_card_lot` 表、按批次列表、收回接口和对应界面）已全部删除。

## 现状核对

- `reconcile_subscription_balance_once` 每 30 秒运行一次。每个周期开始时，它用 `update_balance_reset_last_at_if_older` 按 `period_start_at` 认领本期，然后把余额设为本期额度（`reset_to`，默认 256，试用 8）。周期锚定在 Asia/Shanghai 06:00，长度为 `interval_days`（付费 30 天）。
- 管理员的 `POST /subscriptions/{user_id}/balance/reset` 原来无条件写入 `balance_reset_last_at = 当前 period_start_at`。试用转付费时，这个标记会指向未来的锚点，手动重置会把它往回改，导致 worker 在锚点到来前多重置一次。现已改为只允许向前推进。
- 管理员充值（`PUT /users/{id}/credit`）和编辑用户时保存余额，都只修改余额，不碰订阅表，无需改动。

## 数据模型与迁移

迁移 `f1a2b3c4d5e6` 尚未上线，这次直接原地修改。链路保持 `e0f1a2b3c4d5 → f1a2b3c4d5e6 → a2b3c4d5e6f7`，只有一个 head。迁移是幂等的，PostgreSQL 和 SQLite 都适用。

| 位置 | 内容 |
| --- | --- |
| `credit.reset_cards INTEGER NOT NULL DEFAULT 0` | 当前持有的卡数 |
| `user_subscription.reset_cards_per_period INTEGER NOT NULL DEFAULT 0` | 每期张数 |
| `user_subscription.reset_cards_granted_at BIGINT NULL` | 已认领到哪一期（幂等标记） |
| `ix_credit_log_user_created_at (user_id, created_at)` | 用于用量聚合 |

所有现有行迁移后都是 0，行为与现在一致。没有 `reset_card_lot` 表。卡的变动通过 `subscription_event` 事件和 `credit_log` 留痕。

## 重置卡规则（按实现）

- **到期**：所有卡（订阅发放的和管理员加的）都在本期结束时失效，即下一次 06:00 更新；如果订阅更早结束，则在订阅结束时失效。接口返回 `reset_cards` 和 `reset_cards_expires_at`，后者等于 `min(本期结束, ends_at)`。没有有效订阅时显示 0 张，也无法使用。
- **每期开始**：worker 用 `reset_cards_granted_at` 的条件更新认领本期。多个 worker 同时执行时，只有一个能匹配到行。同一事务内锁住钱包行，把 `credit.reset_cards` **设为** `reset_cards_per_period`：替换原值，不是累加，上期剩下的卡（包括管理员加的）就此作废。认领对每个有效订阅、每期都会执行，即使 N = 0 也执行，所以旧卡一定会被清掉。只有张数发生变化时才写 `reset_cards_granted` 事件，old/new 中记录前后张数。
- **新开通、续费、换计划、`reset` 模式延长、设定到期日时新开一期**：在接口内立即认领本期并设为 N，锚点到来时 worker 不会重复发放。
- **修改每期张数**（单个用户、按分组批量或运维脚本）：只改 N，从下一期开始生效，当前持有的卡不变。
- **管理员加卡**（单个用户或按分组）：在当前张数上加 k，随本期一同到期。
  - 没有有效订阅时：单个用户返回 400；按分组批量时跳过这些用户，并在预览和结果中列出。
  - 加卡前会先补跑一次本期认领（`ensure_period_claimed`）。这样即使管理员恰好在 06:00 到 worker 下次运行之间（最多约 30 秒）加卡，随后的每期替换也不会把这次加的卡冲掉。
- **使用卡**：规则不变。
  - 订阅必须有效，本期额度大于 0。如果本期自动更新还没认领，返回 409。
  - `ResetCards.use_card` 先用 `SELECT … FOR UPDATE` 锁住钱包行，再用一条 `UPDATE credit SET credit = 额度, reset_cards = reset_cards - 1 WHERE reset_cards > 0 AND credit < 额度`，并在同一事务里写 `credit_log`。
  - 记账字段：`reason = "subscription_reset_card"`、`credit_before`、`reset_cards_before`、`reset_cards_after`。同时写 `reset_card_used` 事件。
  - 只改金额，周期不变。
- **订阅结束**：管理员"立即到期"和 worker 的到期清零都会把卡数设为 0（worker 中这一步出错不会阻断余额清零）。没有订阅时卡本来也无法使用。

## 设定到期日（管理订阅）

- 在试用、+30/90/360 天、自定义天数之后新增"设定到期日"选项，带日期选择和"永久"按钮。"永久"填入 `2099-12-31`，这个日期保存在前端常量 `PERMANENT_END_DATE`（`src/lib/utils/subscription.ts`）中；后端上限常量为 `MAX_SUBSCRIPTION_END_DATE`。选中该选项时，"累加 / 重置"切换会隐藏，其他选项不受影响。
- 后端接口为 `POST /subscriptions/{user_id}/extend {ends_on: "YYYY-MM-DD"}`：
  - 与 `months`/`days` 同时传、日期格式不对或日期不存在时，返回 422；
  - `ends_at` 取该日 06:00（订阅时区，默认 Asia/Shanghai），不晚于现在或晚于 2099-12-31 时，返回 400；
  - 缩短和延长都允许。
- **重新锚定**：从 `ends_at` 往回每 30 天（订阅自身的周期长度）一个边界，新锚点取不晚于现在的最后一个边界。下次更新时间就是现在之后的第一个新边界；如果这个边界就是到期时间本身，则到期前不再更新。纯函数 `compute_end_date_schedule` 位于 `utils/subscription_schedule.py`。
- **不会立即重置或发卡**：有效订阅且计划不变时，`UserSubscriptions.set_end_date` 用一条 UPDATE 同时写入 `ends_at`、锚点和两个标记。`balance_reset_last_at` 和 `reset_cards_granted_at` 都改为 `max(旧值, 新本期起点)`，worker 随后运行时既不会重置余额，也不会发卡，余额和卡数都不变。卡是一个计数器，自动跟随新的本期结束。
  - 与规格的唯一差别：如果旧标记大于现在（试用转付费时留下的未来锚点），它属于已被替换的旧周期，改为新本期起点。这样仍然不会触发重置，同时避免新周期的第一个边界被跳过。
  - 如果写入时订阅已不再有效，返回 409。
- **没有有效订阅时**（或换了计划），按自定义天数续费的方式开通付费订阅：starts_at 为现在，周期使用上面的新边界，余额设为本期满额，每期卡数立即生效。
- **事件**：`end_date_set`，old/new 中记录 `ends_at`、`anchor_at`、`next_reset_at` 和 `plan`，同时记录 admin id；new 中另外记录 `ends_on`、`period_start_at` 和 `created_period`。
- **预览**：`POST /subscriptions/{user_id}/end-date/preview {ends_on}` 不写入任何数据，返回新到期时间、距今天数、下次更新时间、本期剩余天数，以及是否会新开订阅。界面上第一次点"应用"只显示预览，按钮随后变为"确认"，再点才提交。界面不显示"不会立即重置额度"之类的提示。

重新锚定的计算结果（"现在"为 2026-09-21 07:00 Asia/Shanghai，周期 30 天），已写入测试：

| 到期日 | 新锚点 | 下次更新 | 本期剩余 | 距今 |
| --- | --- | --- | --- | --- |
| 2026-12-01 | 2026-09-02 06:00 | 2026-10-02 06:00 | 11 天 | 71 天 |
| 2026-10-10（缩短） | 2026-09-10 06:00 | 无（本期即最后一期） | 19 天 | 19 天 |
| 2029-06-30 | 2026-09-14 06:00 | 2026-10-14 06:00 | 23 天 | 1013 天 |
| 2099-12-31 | 2026-08-26 06:00 | 2026-09-25 06:00 | 4 天 | 26764 天 |

## API 变化

| 方法与路径 | 说明 |
| --- | --- |
| `POST /subscriptions/me/reset-card/use` | 使用一张卡 |
| `POST /subscriptions/{user_id}/reset-cards {count, note?}` | 管理员加卡（1–1000 张），没有有效订阅时返回 400 |
| `POST /subscriptions/{user_id}/reset-cards/policy {reset_cards_per_period}` | 修改每期张数（0–100），从下一期生效 |
| `POST /subscriptions/admin/user-tags/preview {tag}` | 按分组预览：匹配人数和名单，`skipped_users`/`skipped_count` 列出没有有效订阅的成员 |
| `POST /subscriptions/admin/user-tags/reset-cards {tag, count, note?, expected_users?}` | 按分组加卡，返回 `granted_users`、`skipped_users`、`skipped_count`；人数和预览不一致时返回 409 |
| `POST /subscriptions/admin/user-tags/reset-cards/policy` | 按分组设置每期张数 |
| `POST /subscriptions/{user_id}/end-date/preview {ends_on}` | 预览设定到期日的结果 |
| `POST /subscriptions/{user_id}/extend` | 新增 `ends_on` 参数 |
| 订阅状态接口 | 返回 `reset_cards`、`reset_cards_expires_at` |

已删除：`GET /{user_id}/reset-cards`（卡批次列表）、`POST /{user_id}/reset-cards/{lot_id}/revoke`，以及上上版的 `POST /groups/id/{id}/reset-cards/grant`。`routers/groups.py`、`Groups/General.svelte` 和 `Groups/EditGroupModal.svelte` 与 HEAD 一致。

分组匹配规则不变：对 `user_tags` 按 `换行 , ， ; ； / |` 拆分后精确匹配某一项。"王乾乾课题组2"不会匹配"王乾乾课题组"，通配符会被转义。

## 界面

- **设置 → 订阅**：显示"重置卡 ×N"，下方一行为"重置卡 N 张，YYYY-MM-DD 06:00 到期"。使用时的确认文案不变。
- **编辑用户 → 管理订阅**：新增"设定到期日"选项，包括日期选择、"永久"按钮、预览框（新到期时间（距今 N 天）、下次更新、本期剩余 N 天，没有有效订阅时提示将开通付费订阅）和确认步骤。
- **编辑用户 → 重置卡**：显示可用张数；可设置每期张数并"应用"；加卡只需张数和可选备注，下方显示"与本期一同到期：YYYY-MM-DD 06:00（剩余 N 天）"，没有有效订阅时"赠送"按钮置灰。说明文字已更新。批次列表和"收回"按钮已删除。
- **用户列表 → 按分组发放重置卡**：分两种操作。
  - 加卡：输入张数和备注，界面说明卡随各自本期到期；预览中列出将被跳过的用户，确认文案包含有效人数和跳过人数，提交后再列出实际跳过的用户。
  - 每期张数：保持不变。
- **分组改名**：zh-CN 中 "User Tags" 为"分组"，"Enter user tags" 为"输入分组"，"Groups" 仍为"权限组"。
- **i18n**：两个语言包各删除本任务上一版留下、现已不用的 11 个键，各新增 16 个键，没有重排其他内容。事件标签新增"设定到期日"，删除"收回重置卡"。

## 运维脚本

`wangh/deploy/ops/set-group-reset-cards.py` 未改动：把分组"王乾乾课题组"中有效订阅的每期张数设为 1。默认 dry-run，加 `--apply` 才写入；新张数从各自的下一期开始生效。本次**没有**对生产环境运行。

```
docker exec -i <webui-container> python - < wangh/deploy/ops/set-group-reset-cards.py
docker exec -i <webui-container> python - --apply < wangh/deploy/ops/set-group-reset-cards.py
```

如果需要本期就有卡，用"按分组发放重置卡 → 加卡"，这些卡随本期到期。

## 测试结果

后端命令：`cd backend && PYTHONPATH=.. ../.venv/bin/python -m pytest -q open_webui/test/unit/<files>`

- `test_subscription_reset_cards.py`：**45 passed**，单独连续运行 5 次全部通过。批次相关的测试已删除。覆盖：
  - 使用：不改周期，之后的定时重置照常；5 种拒绝情况；8 线程同时点击只成功 1 次；读写之间被并发清零时不会双扣；PostgreSQL 编译出 `FOR UPDATE`。
  - 每期开始：计数器被替换为 N，不累加（剩 5 张时设为 2；用掉 1 张后下一期仍是 2）；N = 0 时清空旧卡；6 个 worker 并发只执行一次；手动重置余额后仍会替换；手动重置不会把标记往回改。
  - 管理员：新开通时本期立即生效，worker 不重复；延长时不传字段则保持不变；在本期内修改张数从下一期生效；加卡是在原有张数上累加，到期时间等于本期结束，下一期被替换；没有订阅或订阅已过期时加卡返回 400；06:00 后、worker 运行前加卡不会被冲掉；立即到期、自然到期都会清零，续费后重新设为 N；订阅比本期先结束时，卡随订阅到期；upsert 不传字段时保留原值。
  - 分组：精确匹配；预览列出被跳过的用户；人数变化时返回 409；只给有效订阅的用户加卡；按分组设置每期张数；运维脚本 dry-run 和 apply，下一期生效。
  - 设定到期日：
    - 重新锚定的计算，包括 2026-12-01、2026-10-10、2029-06-30、2099-12-31，以及恰好落在边界上的情况；
    - 修改后立即运行 worker，既不重置余额也不发卡，下一个新边界正常重置；
    - 缩短；
    - 替换旧周期留下的未来标记；
    - 7 种错误输入（当天 06:00 已过、过去日期、2100 年、与天数或月数同时传、日期不存在、格式错误）；
    - 没有有效订阅时开通付费订阅，worker 随后不重置；
    - 预设的天数路径结果不变；
    - 修改与 2 个 worker 并发、重复 6 轮，都不会重置或发卡。
- `test_subscription_usage.py`：**14 passed**；`test_reset_cards_migration.py`：**3 passed**（`credit.reset_cards` 默认值为 0、没有批次表、两次 upgrade 和 downgrade 幂等、迁移链正确）。
- 回归：上述文件加上 `test_subscription_visibility`、`test_credit_usage`、`test_credit_idempotency`、`test_billing_lifecycle`、`test_credit_admission`、`test_relay_billing_boundary`、`test_credit_summary_migration`、`test_new_api_billing`、`test_named_workspace_quota_migration`、`test_workspace_folder_migration`、`test_user_memory`，合计 **198 passed，0 failed**。
- 已有失败（与本次无关）：`test_conversation_analytics.py` 有 3 个用例在基线上就失败；`test_dsh_prompt_admission::test_recovered_provider_refresh_preserves_live_binding_and_credentials` 报 `no such table: model`。
- 前端：`npx vitest run src/lib/utils/subscription.test.ts src/lib/i18n/locales/wanghCopy.test.ts` **8 passed**。`svelte-check` 在本次涉及的文件中没有新问题；`Groups/*.svelte` 的错误和 `EditUserModal` 中 `-moz-appearance` 的 warning 都是原有问题。

## 改动文件

- 后端：
  - `backend/open_webui/migrations/versions/f1a2b3c4d5e6_add_subscription_reset_cards.py`
  - `backend/open_webui/models/credits.py`（`reset_cards` 列、账本索引）
  - `backend/open_webui/models/subscriptions.py`（两列、`claim_period_reset_cards`、`set_end_date`、`ResetCards`）
  - `backend/open_webui/utils/subscription_balance_worker.py`
  - `backend/open_webui/utils/subscription_schedule.py`（`end_date_to_epoch`、`compute_end_date_schedule`）
  - `backend/open_webui/utils/user_tags.py`
  - `backend/open_webui/utils/subscription_usage.py`
  - `backend/open_webui/routers/subscriptions.py`
- 后端测试：`test_subscription_reset_cards.py`、`test_subscription_usage.py`、`test_reset_cards_migration.py`
- 前端：
  - `src/lib/apis/subscriptions/index.ts`
  - `src/lib/utils/subscription.ts`、`subscription.test.ts`
  - `src/lib/components/chat/Settings/Credit.svelte`
  - `src/lib/components/admin/Users/UserList/EditUserModal.svelte`
  - `src/lib/components/admin/Users/UserList/UserTagResetCardsModal.svelte`、`UserList.svelte`
  - en-US 和 zh-CN 的 `translation.json`、`wanghCopy.test.ts`
- 运维脚本：`wangh/deploy/ops/set-group-reset-cards.py`

## 部署说明

- 迁移随启动自动执行（`ENABLE_DB_MIGRATIONS`）。`a2b3c4d5e6f7` 以本迁移为上游，需要一起上线。
- PostgreSQL 上新增带默认值的列只改元数据，不会重写表。`ix_credit_log_user_created_at` 是普通 `CREATE INDEX`，建索引期间会阻塞对 `credit_log` 的写入。如果表很大，建议低峰期上线，或者先手动执行 `CREATE INDEX CONCURRENTLY ix_credit_log_user_created_at ON credit_log (user_id, created_at)`，迁移检测到索引已存在会跳过。
- 上线后 worker 第一次运行会为每个有效订阅认领当前周期并把卡数设为 0（本来就是 0），之后每期替换一次。
- 8 个 Uvicorn worker 同时运行对账循环时，每期替换、加卡和使用都由数据库条件更新加行锁保证只生效一次，不依赖 Redis。
- 回滚：downgrade 会删除这两列、`credit.reset_cards` 和索引，卡数和每期设置会一起丢失，余额和账本不受影响。
