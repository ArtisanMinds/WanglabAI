---
kind: upgrade-guide
description: The locally supplied gemini-3.1-pro alias is removed from Gemini model routes.
---

# Gemini 3.1 Pro local alias removed

English | [中文](guide.zh.md)

## Change

Gemini routes no longer provide the local `gemini-3.1-pro` alias copied from `gemini-3.1-pro-preview`. Profiles that name the alias or override it no longer resolve that model.

## Migration

1. Remove `gemini-3.1-pro` from `models` and `modelOverrides` in the active profile `cordis.patch.yml`.
2. Select another configured Gemini model in Models settings and confirm it appears in the model picker.
