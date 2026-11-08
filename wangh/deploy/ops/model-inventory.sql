-- Model inventory for cleaning up the model market (read-only, no user data).
--
-- Lists every registered model row, the model ids referenced by global UI
-- config, and 90-day run counts per model id. It outputs no user ids, names,
-- emails or message content: only model ids, model display names and counts.
--
-- Run:
--   docker exec -i wanglabai-postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -X' < wangh/deploy/ops/model-inventory.sql

BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '60s';

-- 1) Registered model rows (custom/overlay definitions). Deleting one of these
--    removes only this row and its access grants; logs keep the model id string.
SELECT m.id,
       m.name,
       m.base_model_id,
       m.is_active,
       to_char(to_timestamp(m.updated_at) AT TIME ZONE 'Asia/Shanghai', 'YYYY-MM-DD') AS updated
FROM model m
ORDER BY m.is_active DESC, m.id;

-- 2) Model ids referenced by global config (order list, defaults, task models, groups).
SELECT 'ui.model_order_list' AS setting, jsonb_array_elements_text(COALESCE(c.data::jsonb #> '{ui,model_order_list}', '[]'::jsonb)) AS model_id
FROM (SELECT data FROM config ORDER BY id DESC LIMIT 1) c
UNION ALL
SELECT 'ui.default_models', unnest(string_to_array(COALESCE(c.data::jsonb #>> '{ui,default_models}', ''), ','))
FROM (SELECT data FROM config ORDER BY id DESC LIMIT 1) c
UNION ALL
SELECT 'task.model.default', c.data::jsonb #>> '{task,model,default}'
FROM (SELECT data FROM config ORDER BY id DESC LIMIT 1) c
UNION ALL
SELECT 'task.model.external', c.data::jsonb #>> '{task,model,external}'
FROM (SELECT data FROM config ORDER BY id DESC LIMIT 1) c
ORDER BY 1, 2;

SELECT jsonb_pretty(COALESCE(c.data::jsonb #> '{ui,model_groups}', '[]'::jsonb)) AS model_groups
FROM (SELECT data FROM config ORDER BY id DESC LIMIT 1) c;

-- 3) Runs per model id in the last 90 days (top-level and child runs), newest use first.
SELECT r.model_id,
       COUNT(*) AS runs_90d,
       COUNT(*) FILTER (WHERE r.parent_run_id IS NULL) AS user_turns_90d,
       to_char(to_timestamp(MAX(r.created_at) / 1000) AT TIME ZONE 'Asia/Shanghai', 'YYYY-MM-DD') AS last_used
FROM agent_run r
WHERE r.created_at >= (extract(epoch FROM now() - interval '90 days') * 1000)::bigint
GROUP BY r.model_id
ORDER BY MAX(r.created_at) DESC;

ROLLBACK;
