---
name: video-production
disable-model-invocation: true
user-invocable: true
description: "Create product promos, explainers, kinetic typography, and short motion videos with editable HTML, storyboards, frame previews, and locally rendered MP4. Edit existing footage with the installed media tools."
license: MIT
compatibility: "WanglabAI Executor: Node 22, agent-browser, Chromium, ffmpeg, ffprobe, and CJK fonts. No additional API key or task-time package installation is needed for local motion videos."
metadata:
  author: WanglabAI
  version: 0.8.1
---

# Video Production

Load when the user chooses **视频制作 / Video Production** in the market or invokes `/video-production`. Reply in the user's language and use the current conversation model. The bundle is at `/opt/wangh/bundled-skills/video-production`. Work in the current conversation workspace, keep all project and output paths inside it, and treat bundled resources as read-only. Use the existing workspace editor, previews, file links, and downloads for delivery.

## Choose the production path

- **Motion video from a brief:** use the copied Framewright canvas engine and local renderer below. This creates real MP4 from code; it needs no video generation service, new credentials, npm install, or external assets. The included template supports scenes joined by cuts, readable text, diagrams, and synthesized audio.
- **Existing footage:** inspect the actual files with ffprobe, then use ffmpeg for trims, framing, concatenation, audio and subtitles. Preserve source footage and write an edit list before rendering. For an existing drama project, read `/opt/wangh/bundled-skills/short-drama/skills/short-drama-edit/SKILL.md` and reuse that stage's tools instead of creating another project or renderer. Its optional Remotion route is not installed.
- **New photorealistic footage, voices, or avatars:** use an available platform tool or a provider explicitly configured by the current user. If unavailable, finish the script, shot list, and prompts, identify missing media, and deliver a clearly labeled motion draft if useful. Do not claim that a locally rendered canvas is AI-generated live footage.
- **Browse other approaches:** `reference/video-skills.json` is the copied Awesome Claude Video Skills catalog. It is a reference index, not a set of installed tools. Do not install its projects, run their commands, or infer provider access merely because a link is listed.

## Brief and storyboard

Use the request and supplied material to establish the message, audience, duration, aspect ratio, tone, exact on-screen wording, available assets, and sound. Ask only for information that prevents useful progress. When the user delegates design, state reasonable defaults and proceed. Preserve supplied names, numbers, sources, and requirements.

Save a concise `storyboard.md` with one row per scene: frame range, duration, message, visuals, motion, and audio cue. At 30 fps and 120 BPM, a beat is 15 frames and a bar 60 frames. Keep scene lengths on that grid when compatible with the requested duration. Do not force extra concept approvals when the request already authorizes production.

## Create the editable project

```bash
node /opt/wangh/bundled-skills/video-production/scripts/video.mjs init ./my-video
```

This creates a **new** project directory with `index.html`, `storyboard.md`, and `audio.mjs`. Choose a new path for revisions; existing directories are preserved. When an output path exists, choose a numbered revision such as `my-video-delivery-2`; never delete an existing project, review, or delivery directory to reuse its name. Replace the template's demo `plate('title', ...)` with scenes for the actual brief. Read `reference/framewright/guide.md` before modifying the engine; `reference/framewright/styles.md` supplies visual systems when needed.

The copied references describe upstream tools and optional painting/world engines that are not bundled here. Use their scene design and timing guidance; use the `video.mjs` commands in this entry for initialization, previews, and rendering. Keep patches focused on the scene block instead of rewriting the engine.

Keep the engine and boot section, `window.__ready`, and the `window.RISO` API intact. `RISO.frame(frame,width,seed)` returns a PNG, `RISO.contact(...)` a contact sheet, and `RISO.curves()` the audio timeline. Frame rendering must depend only on the frame number, seed, and width. Use the provided seeded random generators. Do not use clocks, `Math.random`, persistent drawing state, CSS animation, or live animation time inside scene drawing. The template's `requestAnimationFrame` playback loop is only for interactive preview.

Keep the HTML self-contained, using canvas geometry and installed fonts. No CDN, remote fonts, external scripts, or linked media. Use `vecText` or native canvas text with `"Noto Sans CJK SC", sans-serif` for Chinese; the pixel-font helper supports ASCII only. Size and wrap text to fit the requested aspect. Keep key information within safe margins and leave space for platform overlays in vertical videos. The renderer blocks HTTP and HTTPS requests.

## Preview before rendering

```bash
node /opt/wangh/bundled-skills/video-production/scripts/video.mjs inspect ./my-video/index.html ./my-video-review --width 640 --aspect 16:9
```

Open `contact-sheet.png` and `cover.png` with the available image viewer. Check legibility, clipping, framing, scene changes, factual values, and the first and last scene. Fix concrete problems and inspect again in a new output directory. The command checks five samples per scene in forward and reverse order; this is a sampled determinism check, not proof of every visual state.

If an image viewer is unavailable, deliver the previews and clearly state that visual review remains pending. Pixel statistics and ASCII images cannot establish legibility or composition. After technical checks pass, continue only for a concrete defect or an unmet requirement.

The review directory also contains `curves.json`. For requested synthesized sound, read `reference/framewright/audio.md`, edit the project's `audio.mjs` events to fit the actual scenes, copy the latest `curves.json` into the project, and run `node audio.mjs track.wav` from that project directory. Do not overwrite an existing track without authorization. This synthesizes tones and effects, not speech; omit the track when silence is requested. Do not label a waveform inspection as listening to the audio.

## Render and verify

```bash
node /opt/wangh/bundled-skills/video-production/scripts/video.mjs render ./my-video/index.html ./my-video-delivery --width 1280 --aspect 16:9
# Add --audio ./my-video/track.wav only when that actual audio file is ready.
```

Supported aspect ratios: `16:9`, `9:16`, `1:1`, and `4:5`. Use an even width from 160 to 3840, `--seed 7` by default, and a new output directory. The renderer uses a private agent-browser session and closes only that session when finished. No desktop browser, shared browser session, server, or task-time dependency installation is needed.

The output includes `video.mp4` (H.264, optional AAC audio), `cover.png` from the middle of the first scene, `contact-sheet.png`, `encoded-frame.png` extracted from the actual MP4, `curves.json`, `report.json`, and frame PNGs. Audio is padded or trimmed to the intended video duration. `report.json` records actual ffprobe streams, frame count, dimensions, and duration; mismatched frame count or duration fails the command. Open the encoded frame as well as the contact sheet and correct visible defects before delivery.

Deliver links to the MP4, editable HTML, storyboard, and cover. State actual duration and dimensions, whether audio is included, and any missing media or visual limitations. Preserve previous projects, inputs, outputs, and review evidence. An MP4's technical verification does not replace visual or audio review.

## Sources

The catalog and its license come from the user's local Awesome Claude Video Skills checkout. The Framewright engine, soundtrack template, storyboard template, and selected references are copied unchanged from its MIT source. `UPSTREAM.json` records exact commits and SHA-256 hashes. The local `scripts/video.mjs` adapts rendering to the browser and ffmpeg already installed in WanglabAI.
