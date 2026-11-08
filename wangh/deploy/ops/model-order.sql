-- Set the global model order (ui.model_order_list), 2026-11-06.
--
-- The model picker groups by vendor in the ui.model_groups order (OpenAI,
-- Anthropic, Google, DeepSeek, xAI, Moonshot AI, Zhipu, Image); this list
-- orders models inside each group: newest flagship first, then faster or
-- older models. Ids that no longer exist are dropped; existing active models
-- not listed here are appended alphabetically so nothing disappears.
-- Only the latest config row's ui.model_order_list is changed. The final line
-- prints the list as JSON for writing the same value to Redis.

\set ON_ERROR_STOP on
BEGIN;

CREATE TEMP TABLE wanted (id text PRIMARY KEY, pos int) ON COMMIT DROP;
INSERT INTO wanted VALUES
  -- OpenAI
  ('gpt-6.1-sol', 10), ('gpt-6-astra', 11), ('gpt-6-sol', 12),
  ('ChatGPT 5.6 sol', 13), ('ChatGPT 5.6 terra', 14), ('ChatGPT 4o mini', 15),
  -- Anthropic
  ('claude-opus-5-5', 20), ('claude-sonnet-5-5', 21), ('Claude opus 5', 22), ('Claude sonnet 5', 23),
  -- Google
  ('gemini-4-argon', 30), ('gemini-3.8-flash', 31),
  -- DeepSeek
  ('deepseek-flash', 40),
  -- xAI
  ('grok-4.7', 50), ('Grok 4.6', 51),
  -- Moonshot AI
  ('kimi-k3.1-pro', 60), ('kimi-k3', 61),
  -- Zhipu
  ('glm-5.3', 70), ('glm-5.3-flash', 71),
  -- Image
  ('gpt-image-2.6-flare', 80), ('gpt-image-2.6-sunburst', 81),
  ('nano-banana-pro', 82), ('nano-banana-2.1', 83), ('Seedream-5-Pro', 84),
  ('gpt-image-2.5-flare', 85), ('gpt-image-2.5-sunburst', 86),
  ('grok-imagine-image', 87), ('Grok image', 88);

CREATE TEMP TABLE new_order ON COMMIT DROP AS
SELECT m.id, COALESCE(w.pos, 1000) AS pos
FROM model m LEFT JOIN wanted w ON w.id = m.id
WHERE w.id IS NOT NULL OR m.is_active;

DO $$
BEGIN
  IF (SELECT count(*) FROM new_order) < 15 THEN
    RAISE EXCEPTION 'order list unexpectedly short: %', (SELECT count(*) FROM new_order);
  END IF;
END $$;

UPDATE config c
SET data = jsonb_set(c.data::jsonb, '{ui,model_order_list}',
                     (SELECT jsonb_agg(id ORDER BY pos, lower(id)) FROM new_order))::json,
    version = COALESCE(c.version, 0) + 1,
    updated_at = now()
WHERE c.id = (SELECT id FROM config ORDER BY id DESC LIMIT 1);

COMMIT;

\pset tuples_only on
\pset format unaligned
SELECT (data::jsonb #> '{ui,model_order_list}')::text FROM config ORDER BY id DESC LIMIT 1;
