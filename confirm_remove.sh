#!/usr/bin/env bash
set -euo pipefail

cat >&2 <<'MSG'
拒绝执行：WanglabAI 已冻结生产和持久化数据边界。

此脚本不再执行 docker compose down -v，也不会删除容器、卷、数据库或用户数据。
开发栈的停机/清理必须由经过审查的候选部署脚本执行，并明确绑定
wanglabai-rc13（端口 9900）及其候选卷。
MSG
exit 78
