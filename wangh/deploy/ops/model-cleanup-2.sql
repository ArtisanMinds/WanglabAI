-- Second model cleanup (user, 2026-11-06): delete claude-fable-5-1 and "ChatGPT 5.5",
-- and update the global model order: drop removed ids, swap 2.5 image models for
-- 2.6 and nano-banana-2 for 2.1, and insert the new models next to their family.
--
-- Touches only `model`, `access_grant` (resource_type 'model') and the
-- ui.model_order_list key of the latest `config` row. No usage, billing, run or
-- chat rows. The final SELECT prints the new order as one JSON line so the
-- caller can write the same value to Redis (OpenWebUI reads config from Redis
-- first; a database-only change would be shadowed).

\set ON_ERROR_STOP on
BEGIN;

CREATE TEMP TABLE retired (id text PRIMARY KEY) ON COMMIT DROP;
INSERT INTO retired VALUES ('claude-fable-5-1'), ('ChatGPT 5.5');

DO $$
BEGIN
  IF (SELECT count(*) FROM model) <> 30 THEN
    RAISE EXCEPTION 'expected 30 model rows, found %', (SELECT count(*) FROM model);
  END IF;
  IF (SELECT count(*) FROM model m JOIN retired r USING (id)) <> 2 THEN
    RAISE EXCEPTION 'targets missing';
  END IF;
  IF EXISTS (SELECT 1 FROM model WHERE base_model_id IN (SELECT id FROM retired)) THEN
    RAISE EXCEPTION 'a remaining model is based on a removed id';
  END IF;
END $$;

DELETE FROM access_grant g USING retired r WHERE g.resource_type = 'model' AND g.resource_id = r.id;
DELETE FROM model m USING retired r WHERE m.id = r.id;

-- Rewrite the order list, keeping the existing order.
CREATE TEMP TABLE old_order ON COMMIT DROP AS
SELECT value AS id, ord
FROM (SELECT data FROM config ORDER BY id DESC LIMIT 1) c,
     jsonb_array_elements_text(COALESCE(c.data::jsonb #> '{ui,model_order_list}', '[]'::jsonb)) WITH ORDINALITY AS t(value, ord);

CREATE TEMP TABLE new_order ON COMMIT DROP AS
WITH mapped AS (
  SELECT CASE id
           WHEN 'gpt-image-2.5-flare' THEN 'gpt-image-2.6-flare'
           WHEN 'gpt-image-2.5-sunburst' THEN 'gpt-image-2.6-sunburst'
           WHEN 'nano-banana-2' THEN 'nano-banana-2.1'
           ELSE id END AS id,
         ord::numeric AS pos
  FROM old_order
  WHERE id NOT IN ('ChatGPT 5.5', 'Gemini 3.1 pro', 'gpt-image-2.5', 'claude-fable-5-1')
),
additions(id, after_id) AS (
  VALUES ('claude-sonnet-5-5', 'Claude sonnet 5'),
         ('gemini-4-argon', 'gemini-3.8-flash'),
         ('glm-5.3-flash', 'glm-5.3'),
         ('kimi-k3.1-pro', 'kimi-k3'),
         ('Seedream-5-Pro', 'nano-banana-pro')
),
placed AS (
  SELECT id, pos FROM mapped
  UNION ALL
  SELECT a.id, COALESCE((SELECT m.pos FROM mapped m WHERE m.id = a.after_id), 1000) + 0.5
  FROM additions a
)
SELECT id, min(pos) AS pos
FROM placed
WHERE id IN (SELECT id FROM model)
GROUP BY id;

DO $$
BEGIN
  IF (SELECT count(*) FROM new_order) < 20 THEN
    RAISE EXCEPTION 'new order list unexpectedly short: %', (SELECT count(*) FROM new_order);
  END IF;
END $$;

UPDATE config c
SET data = jsonb_set(c.data::jsonb, '{ui,model_order_list}',
                     (SELECT jsonb_agg(id ORDER BY pos) FROM new_order))::json,
    version = COALESCE(c.version, 0) + 1,
    updated_at = now()
WHERE c.id = (SELECT id FROM config ORDER BY id DESC LIMIT 1);

COMMIT;

\pset tuples_only on
\pset format unaligned
SELECT (data::jsonb #> '{ui,model_order_list}')::text FROM config ORDER BY id DESC LIMIT 1;
