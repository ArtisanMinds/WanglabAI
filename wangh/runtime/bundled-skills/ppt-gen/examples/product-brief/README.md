# Product Brief Example

A two-slide, self-contained PPTD project with a product photograph, editable
title and specification table, source link, speaker notes, and entrance effects.
The photograph and product facts are reused from the authorized upstream
`open-ppt-skill/example/xiaomi-yu7-ppt-animation` example. They are credited to
Xiaomi EV; check current product specifications before publishing a derived deck.

Copy this example directory into the session workspace, then run from that copy:

```sh
python3 /opt/wangh/bundled-skills/ppt-gen/scripts/export_pptx.py \
  product-brief.pptd --output product-brief.pptx \
  --project-archive product-brief-project.zip
python3 /opt/wangh/bundled-skills/ppt-gen/scripts/export_images.py \
  product-brief.pptx --output-dir product-brief-review
```

Keep the project directory alongside the PowerPoint file. The ZIP includes every
page and referenced image, so its contents can be edited and exported locally.
The source project remains unchanged by export.
