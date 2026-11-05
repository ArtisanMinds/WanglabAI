---
name: image-generation
user-invocable: false
description: Art direction and result checks for the generate_image tool. Load it before the first generated or edited image in a conversation, for any picture request such as a photo, illustration, poster, banner, cover, wallpaper, avatar, icon or logo concept, sticker, mockup, restyle, retouch, background change, or adding or removing objects. Chinese requests include 画, 生成图片, 生图, 出图, 海报, 配图, 头像, 壁纸, 改图, P图, 换背景, 卡通化, 动漫风, 像素风, 水彩, 素描, 油画, 风格化 and 再来一张.
---

# Image Generation

The user asks for an image and receives one. Do the art direction yourself with `generate_image`. Do not show the prompt, tool arguments or file IDs unless the user asks or something fails. Reply in the user's language.

## Workflow

1. Start right away. Choose aspect ratio, style and composition from the context. Ask only when a missing detail would make the result useless, such as the exact headline for a poster.
2. Write the prompt with the rules below.
3. Call `generate_image` once per requested image. Generate variants only when the user asks for options, because each image is charged.
4. When the result includes the image itself, check it once. Regenerate at most once, and only for an objective defect: garbled or misspelled text, a missing requested element, the wrong aspect ratio, or a watermark. Do not regenerate for taste.
5. Reproduce the returned Markdown image and download link, add one short sentence about the result, and offer one natural next step only when it helps.
6. For follow-ups such as "make it brighter", "换成蓝色" or "remove the cup", edit the latest image by passing its file ID in `reference_image_ids`, and restate what must stay the same.

## Writing the Prompt

Write the prompt in English. Text that must appear in the image stays in its own language and is quoted exactly.

- When the user is specific, keep every detail. Order and structure it without adding ideas.
- When the user is vague, take the obvious reading and add medium, composition, lighting, palette and intended use where that improves the result.
- Never add characters, objects, brands, slogans or text that the request does not imply.

Use only the lines that help:

```text
Use case: <photo | product shot | illustration | logo concept | ui mockup | infographic | poster | sticker | edit>
Asset type: <landing hero, app icon, book cover, social post ...>
Primary request: <one sentence>
Input images: <Image 1: edit target; Image 2: style reference>
Scene/backdrop: <environment>
Subject: <main subject with concrete details>
Style/medium: <photoreal 50mm | flat vector | watercolor | 3D clay render | ink wash ...>
Composition: <framing and placement, e.g. subject on the right third, empty sky top-left for a title>
Lighting/mood: <golden hour, soft studio, low-key ...>
Color palette: <2-4 colors or a feel>
Text (verbatim): "<exact text>" - <font feel>, <placement>
Constraints: <must keep / must avoid>; no watermark
```

Put the scene first, then the subject, details and constraints. Use camera language for photos, such as lens, depth of field and angle. Name the medium for illustrations.

## Size

Output is always 1K. Choose `aspect_ratio` from the destination:

| Destination | `aspect_ratio` |
| --- | --- |
| Avatar, icon, sticker, square social post | `1:1` |
| Website hero, slide, video thumbnail, banner | `16:9` |
| Phone wallpaper, story, short-video cover | `9:16` |
| Poster, flyer, book cover, portrait photo | `3:4` or `2:3` |
| Landscape photo, product shot | `3:2` or `4:3` |

`auto` follows the last reference image; without references it makes a square. Keep `auto` for edits that should preserve the original framing.

## Text in Images

- Keep in-image text short. Headlines work better than paragraphs. Chinese, Japanese and Korean text is supported.
- State where the text goes, how large it is and what it looks like, for example "large brush-calligraphy title centered in the upper third".
- Spell unusual words and brand names letter by letter and ask for a verbatim rendering.
- If the user gave no text, write "no text". Do not invent copy.
- Always read the text when checking the result. Garbled text is the most common defect worth one retry.

## Recipes

- Photo or lifestyle scene: a real place, real textures and natural light; give lens and depth of field. "candid, editorial" avoids a stock look.
- Product shot: surface, backdrop color and lighting setup. Write "no logos" unless the user supplied one. Leave negative space for page layouts.
- Illustration or concept art: medium, texture, palette and level of detail. For a series, repeat the same style line word for word.
- Logo or icon concept: simple bold shapes that read at small sizes, a limited palette and a centered mark with padding. Mention that a production logo should be redrawn as a vector.
- Poster or cover: scene and mood first, then each text line verbatim in its hierarchy (title, subtitle, date), with clear space reserved for it.
- Photo restyle (cartoon, anime, pixel art, watercolor, sketch, oil painting): pass the photo as a reference and describe a complete redraw. Keep the same people with recognizable faces, expressions, hairstyles and outfits, and the same pose, framing and background layout. Prefer this over filter code.
- Sticker or cutout: a thick white die-cut border isolated on a plain background; check the edges.

Build charts, diagrams, UI and simple geometric icons as code or SVG instead, because they must stay precise and editable.

## Edits

- Start with `Edit Image 1:` and state what changes, then what stays: identity, face, pose, framing, colors, text and background as relevant.
- Change one thing per round and repeat the unchanged list word for word in every round so details do not drift.
- Style reference: `Use Image 2 only as a style reference (palette, brushwork, lighting); do not copy its subject or layout.`
- Compositing: `Place the product from Image 2 onto the table in Image 1; match perspective, lighting and shadows.`
- Background: `Edit Image 1: replace only the background with ...; keep the subject's edges, colors and lighting unchanged.`
- Images pasted in the conversation have file IDs only when they were attached. If an image has no file ID, describe it in the prompt and generate from scratch, or ask the user to attach it.

## Failures

Explain failures briefly in non-technical terms.

- Insufficient credit or no access to the image model: tell the user; do not retry.
- A content refusal: rephrase within the policy once, or tell the user plainly why the image cannot be made. Never try to evade the policy.
- The provider failed or returned no image: retry once, then report it.
- The call was already submitted: do not retry the same call; report the result already returned.

## Always Avoid

Watermarks and signatures, text or logos nobody asked for, cluttered compositions, imitating a named living artist's style, and realistic images of real, identifiable people in fabricated situations.
