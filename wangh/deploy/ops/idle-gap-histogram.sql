-- Idle-gap histogram for choosing AGENT_IDLE_TIMEOUT_MINUTES.
--
-- Read-only and aggregate-only: the output has bucket labels, counts and
-- percentiles. No user ids, chat ids, names, emails or message content.
--
-- Run against the production PostgreSQL as a read-only role, for example:
--   psql "$WANGLAB_DATABASE_URL" -X -A -F $'\t' -f wangh/deploy/ops/idle-gap-histogram.sql
--
-- Measured quantity: within one conversation (agent_session), the time from
-- the end of one top-level user turn (agent_run.finished_at) to the start of the
-- next user turn (agent_run.created_at). This is exactly the time an executor
-- and its DSH session sit idle between turns. Child runs (subagents, workflow
-- steps) are not user turns and are excluded. Timestamps are milliseconds.
--
-- How to use the result: gaps under ~2 h are "resume within the same sitting";
-- longer gaps are new sittings and are not worth keeping an executor for.
-- Query 2 (one conversation) sizes the DSH session lifetime,
-- AGENT_IDLE_TIMEOUT_MINUTES (compose: WANGLAB_AGENT_IDLE_TIMEOUT_MINUTES);
-- read "share_resumed_within_<N>m" for the coverage of a candidate. Query 3
-- (one user, any conversation) sizes the shared executor lifetime,
-- AGENT_TERMINAL_IDLE_TIMEOUT_MINUTES (compose:
-- WANGLAB_TERMINALS_IDLE_TIMEOUT_MINUTES), which must not be shorter than the
-- DSH value. Round both UP to a multiple of 5.

BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '60s';

-- 1) Histogram of within-conversation gaps over the last 30 days.
WITH turns AS (
    SELECT
        session_id,
        created_at,
        LAG(COALESCE(finished_at, updated_at)) OVER (
            PARTITION BY session_id ORDER BY created_at
        ) AS previous_end
    FROM agent_run
    WHERE parent_run_id IS NULL
      AND created_at >= (EXTRACT(EPOCH FROM now() - INTERVAL '30 days') * 1000)::bigint
),
gaps AS (
    SELECT GREATEST(created_at - previous_end, 0) / 60000.0 AS gap_minutes
    FROM turns
    WHERE previous_end IS NOT NULL
),
buckets AS (
    SELECT
        CASE
            WHEN gap_minutes < 1 THEN 0
            WHEN gap_minutes < 120 THEN 1 + FLOOR(gap_minutes / 5)::int
            WHEN gap_minutes < 480 THEN 100
            WHEN gap_minutes < 1440 THEN 101
            ELSE 102
        END AS bucket_order,
        gap_minutes
    FROM gaps
)
SELECT
    CASE
        WHEN bucket_order = 0 THEN '00: <1m'
        WHEN bucket_order = 100 THEN '2h-8h'
        WHEN bucket_order = 101 THEN '8h-24h'
        WHEN bucket_order = 102 THEN '>=24h'
        ELSE LPAD(((bucket_order - 1) * 5)::text, 3, '0') || '-'
             || LPAD((bucket_order * 5)::text, 3, '0') || 'm'
    END AS gap_bucket,
    COUNT(*) AS turns,
    ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2) AS percent,
    ROUND(100.0 * SUM(COUNT(*)) OVER (ORDER BY bucket_order)
          / SUM(COUNT(*)) OVER (), 2) AS cumulative_percent
FROM buckets
GROUP BY bucket_order
ORDER BY bucket_order;

-- 2) Percentiles and coverage of candidate timeouts for same-sitting resumes.
WITH turns AS (
    SELECT
        session_id,
        created_at,
        LAG(COALESCE(finished_at, updated_at)) OVER (
            PARTITION BY session_id ORDER BY created_at
        ) AS previous_end
    FROM agent_run
    WHERE parent_run_id IS NULL
      AND created_at >= (EXTRACT(EPOCH FROM now() - INTERVAL '30 days') * 1000)::bigint
),
gaps AS (
    SELECT GREATEST(created_at - previous_end, 0) / 60000.0 AS gap_minutes
    FROM turns
    WHERE previous_end IS NOT NULL
),
same_sitting AS (
    SELECT gap_minutes FROM gaps WHERE gap_minutes < 120
)
SELECT
    (SELECT COUNT(*) FROM gaps) AS all_gaps,
    COUNT(*) AS same_sitting_gaps,
    ROUND(PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY gap_minutes)::numeric, 1) AS same_sitting_p50_minutes,
    ROUND(PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY gap_minutes)::numeric, 1) AS same_sitting_p75_minutes,
    ROUND(PERCENTILE_CONT(0.90) WITHIN GROUP (ORDER BY gap_minutes)::numeric, 1) AS same_sitting_p90_minutes,
    ROUND(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY gap_minutes)::numeric, 1) AS same_sitting_p95_minutes,
    ROUND(100.0 * AVG((gap_minutes <= 10)::int), 1) AS share_resumed_within_10m,
    ROUND(100.0 * AVG((gap_minutes <= 15)::int), 1) AS share_resumed_within_15m,
    ROUND(100.0 * AVG((gap_minutes <= 20)::int), 1) AS share_resumed_within_20m,
    ROUND(100.0 * AVG((gap_minutes <= 30)::int), 1) AS share_resumed_within_30m
FROM same_sitting;

-- 3) Same measure for the executor, which is shared by all of a user's
-- conversations: gap between consecutive top-level turns of one user in any
-- conversation. The user id is used only for partitioning and never output.
WITH turns AS (
    SELECT
        created_at,
        LAG(COALESCE(finished_at, updated_at)) OVER (
            PARTITION BY user_id ORDER BY created_at
        ) AS previous_end
    FROM agent_run
    WHERE parent_run_id IS NULL
      AND created_at >= (EXTRACT(EPOCH FROM now() - INTERVAL '30 days') * 1000)::bigint
),
gaps AS (
    SELECT GREATEST(created_at - previous_end, 0) / 60000.0 AS gap_minutes
    FROM turns
    WHERE previous_end IS NOT NULL
)
SELECT
    COUNT(*) FILTER (WHERE gap_minutes < 120) AS same_sitting_gaps,
    ROUND((PERCENTILE_CONT(0.90) WITHIN GROUP (ORDER BY gap_minutes)
           FILTER (WHERE gap_minutes < 120))::numeric, 1) AS user_same_sitting_p90_minutes
FROM gaps;

ROLLBACK;
