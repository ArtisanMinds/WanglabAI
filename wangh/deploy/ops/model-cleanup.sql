-- Remove retired model definitions (confirmed by the user on 2026-11-06: groups A and B).
--
-- Deletes only rows in `model` and their `access_grant` rows. Usage, billing,
-- credit_log, agent_run, chat and message rows store the model id as a plain
-- string and are not touched. Old chats that used a removed id fall back to an
-- available model when continued.
--
-- Guards (any failure rolls back everything):
--   * exactly 63 model rows before, 33 targets all present, 30 rows after
--   * no protected model is in the target list, and all protected models still exist
--   * no remaining row uses a removed id as its base_model_id
--
-- Global config (ui.model_order_list etc.) is NOT edited here: OpenWebUI caches it
-- in Redis, so a database-only edit would be shadowed. Fix the order in the admin
-- UI after this runs; ids that no longer exist are simply skipped.
--
-- Run right before the 0.9.0 webui restart so in-process model caches are rebuilt:
--   docker exec -i wanglabai-postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -X -v ON_ERROR_STOP=1' < wangh/deploy/ops/model-cleanup.sql

BEGIN;

CREATE TEMP TABLE retired (id text PRIMARY KEY) ON COMMIT DROP;
INSERT INTO retired VALUES
  -- A: inactive, not in the order list
  ('ChatGPT 4o'), ('ChatGPT 5.2'), ('ChatGPT 5.4'), ('Claude haiku 4.5'), ('Deepseek'),
  ('deepseek-v4-flash-vision-exp'), ('Doubao 2.0 pro'), ('Gemini 2.5'), ('Gemini 3.1'),
  ('Gemini 3.1 flash'), ('Gemini 3.5 flash'), ('Gemini 3.6 flash'), ('GLM 5'), ('GLM 5.2'),
  ('Grok 4.2'), ('Grok 4.2 multi-agent'), ('Grok 4.3'), ('Grok 4.5'), ('Kimi k2.5'),
  ('Qwen 3.5'), ('claude-fable-5'),
  -- B: superseded or duplicate
  ('gpt-image-2.5'), ('gpt-image-2.5-flare'), ('gpt-image-2.5-sunburst'),
  ('nano-banana-2'), ('nano banana 2'), ('nano banana pro'), ('GPT-5 image'),
  ('ChatGPT 6 Astra'), ('ChatGPT 5.6 luna'), ('Claude opus 4.8'), ('Deepseek v4 flash'),
  ('Gemini 3.1 pro');

CREATE TEMP TABLE protected (id text PRIMARY KEY) ON COMMIT DROP;
INSERT INTO protected VALUES
  ('deepseek-v4-pro'), ('Deepseek v4 pro'), ('deepseek-flash'), ('gpt-6-astra'), ('gpt-6.1-sol'),
  ('gpt-6-sol'), ('ChatGPT 4o mini'), ('claude-opus-5-5'), ('gemini-4-argon'),
  ('gpt-image-2.6-flare'), ('gpt-image-2.6-sunburst'), ('nano-banana-2.1'), ('nano-banana-pro');

DO $$
BEGIN
  IF (SELECT count(*) FROM model) <> 63 THEN
    RAISE EXCEPTION 'expected 63 model rows, found %', (SELECT count(*) FROM model);
  END IF;
  IF (SELECT count(*) FROM retired) <> 33 THEN
    RAISE EXCEPTION 'expected 33 targets';
  END IF;
  IF (SELECT count(*) FROM model m JOIN retired r ON r.id = m.id) <> 33 THEN
    RAISE EXCEPTION 'missing targets: %', (SELECT string_agg(r.id, ', ') FROM retired r LEFT JOIN model m ON m.id = r.id WHERE m.id IS NULL);
  END IF;
  IF EXISTS (SELECT 1 FROM retired r JOIN protected p ON p.id = r.id) THEN
    RAISE EXCEPTION 'a protected model is in the target list';
  END IF;
  IF (SELECT count(*) FROM model m JOIN protected p ON p.id = m.id) <> (SELECT count(*) FROM protected) THEN
    RAISE EXCEPTION 'a protected model is missing before cleanup';
  END IF;
  IF EXISTS (SELECT 1 FROM model m JOIN retired r ON r.id = m.base_model_id WHERE m.id NOT IN (SELECT id FROM retired)) THEN
    RAISE EXCEPTION 'a remaining model is based on a removed id: %',
      (SELECT string_agg(m.id, ', ') FROM model m JOIN retired r ON r.id = m.base_model_id WHERE m.id NOT IN (SELECT id FROM retired));
  END IF;
END $$;

DELETE FROM access_grant g USING retired r
WHERE g.resource_type = 'model' AND g.resource_id = r.id;

DELETE FROM model m USING retired r WHERE m.id = r.id;

DO $$
BEGIN
  IF (SELECT count(*) FROM model) <> 30 THEN
    RAISE EXCEPTION 'expected 30 model rows after cleanup, found %', (SELECT count(*) FROM model);
  END IF;
END $$;

SELECT id, name, base_model_id, is_active FROM model ORDER BY is_active DESC, id;

COMMIT;
