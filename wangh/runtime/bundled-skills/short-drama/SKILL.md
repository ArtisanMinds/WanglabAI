---
name: short-drama
disable-model-invocation: true
user-invocable: true
description: "Develop short dramas and comic dramas from an idea, source material, or an existing project. Reuse Drama Skills for source analysis, story development, scripts, visual continuity, storyboards, image and video prompts, review, and editing existing media."
license: MIT
compatibility: "Python 3.12, ffmpeg, ffprobe, and Chinese fonts are installed in the WanglabAI Executor."
metadata:
  author: zenstory-ai
  version: 0.11.2
---

# Drama Skills

## WanglabAI runtime

Load this workflow when the user chooses it in the market or invokes `/short-drama`. Reply in the user's language. Reuse the copied upstream workflow and scripts; read only the stage needed for the current request.

The suite is installed at `/opt/wangh/bundled-skills/short-drama/skills`. The stages below are resources of this one workflow. References to `$short-drama-*` in the upstream documents select a stage, not a separate agent: read its `SKILL.md` at the path below and perform the task with the current conversation model. Do not require another skill installation or turn on subagents or workflows.

Keep the current conversation workspace as the working directory. Store project files under a relative project directory such as `my-drama/`; read source material from this conversation's attachments or selected folder. Resources under `/opt/wangh/bundled-skills` are read-only. Resolve a stage's scripts and references against that stage's installed directory, not the project or shell working directory. Dependencies are already available; do not install packages during a task.

Use the existing workspace editor, Markdown preview, and file downloads for scripts, plans, progress, and deliverables. For a project overview, run the upstream `project_tool.py status` command and summarize its actual results with links to the project documents. These workspace controls replace the upstream desktop Dashboard commands: do not start `dashboard_server.py`, detach a server, open a new port, or use `--open`.

## Choose a stage

Read the applicable upstream entry before starting. All paths below are relative to this bundle's directory.

| Request | Upstream entry |
| --- | --- |
| Initialize or continue a project; choose the next stage | [Project workflow](skills/short-drama/SKILL.md) |
| Analyze a novel or other long source | [Source analysis](skills/short-drama-novel-analyze/SKILL.md) |
| Develop an idea, adaptation, or episode outline | [Story development](skills/short-drama-develop/SKILL.md) |
| Write or revise episode scripts | [Script writing](skills/short-drama-write/SKILL.md) |
| Break down a script into production scenes and shot requirements | [Production breakdown](skills/short-drama-breakdown/SKILL.md) |
| Define characters, costumes, locations, and props | [Visual continuity](skills/short-drama-assets/SKILL.md) |
| Write image prompts | [Image prompts](skills/short-drama-image-prompts/SKILL.md) |
| Plan shots and keyframes | [Storyboards](skills/short-drama-storyboard/SKILL.md) |
| Write video and music prompts | [Video prompts](skills/short-drama-video-prompts/SKILL.md) |
| Review scripts, continuity, and prompts | [Review](skills/short-drama-review/SKILL.md) |
| Edit media that already exists in the workspace | [Editing](skills/short-drama-edit/SKILL.md) |
| Prepare or collect explicitly requested media production | [Production](skills/short-drama-produce/SKILL.md) |

## Project files

Reuse the upstream five-document workflow: each episode maintains its script, visual decisions, storyboard, image prompts, and video prompts as needed. Keep existing names and stable IDs. Do not invent missing source material, references, or completed production. Read only the current episode and its direct inputs; use the upstream indexing tools for long novels or multi-episode scripts.

Initialize a project with the actual confirmed brief and language:

```bash
python3 /opt/wangh/bundled-skills/short-drama/skills/short-drama/scripts/project_tool.py init ./my-drama --title "Project title"
```

Reuse `status` to inspect progress and `export` to deliver the selected project files. Keep an export inside the current workspace and outside the project itself, for example `./drama-delivery/`. Return workspace-relative links to the original documents and exported files.

## Media tools

Writing scripts, storyboards, and image or video prompts uses the current model and needs no external media provider. Existing footage can be edited with the installed ffmpeg and ffprobe; use the upstream default ffmpeg subtitle path. The optional Remotion renderer is not installed, so do not select it or promise its animated overlays.

The upstream production adapters are optional resources, not a configured WanglabAI media service. Do not invent provider access, use shared service credentials, or treat the app's model selection as an adapter configuration. For actual production, use an already available platform tool or an adapter explicitly configured for the current user and follow the upstream preview and confirmation process. If neither is available, deliver the prompts and reference plan and state which media still needs generating. Writing video prompts does not imply a video generation endpoint exists.

## Provenance

The `skills/` directory copies Drama Skills v0.11.2 without source changes. [UPSTREAM.json](UPSTREAM.json) records the commit and file hashes; [LICENSE](LICENSE) retains the upstream MIT license. The runtime mapping above replaces desktop-specific installation and Dashboard instructions.
