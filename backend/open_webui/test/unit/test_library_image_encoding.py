"""Request compression must preserve scientific strokes, colors and budgets."""

import base64
from io import BytesIO
import random

from PIL import Image, ImageDraw

from open_webui.utils.library.layout import encode_vision_image


def _crop(picture):
    buffer = BytesIO()
    picture.save(buffer, format="PNG")
    return {"image": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode(),
            "width": picture.width, "height": picture.height}


def _picture(crop):
    return Image.open(BytesIO(base64.b64decode(crop["image"].split(",", 1)[1]))).convert("RGB")


def test_transparency_is_composited_on_white():
    picture = Image.new("RGBA", (40, 30), (0, 0, 0, 0))
    picture.putpixel((20, 15), (200, 0, 0, 128))
    encoded = encode_vision_image(_crop(picture), allow_jpeg=False)
    actual = _picture(encoded)
    assert actual.getpixel((0, 0)) == (255, 255, 255)
    assert actual.getpixel((20, 15)) == (227, 127, 127)


def test_thin_formula_strokes_and_figure_colors_remain_pixel_exact():
    picture = Image.new("RGB", (900, 160), "white")
    draw = ImageDraw.Draw(picture)
    draw.text((15, 15), "x2 = lambda (x2 - x1**2)", fill="black")
    draw.line((20, 30, 800, 30), fill="black", width=1)
    draw.line((200, 50, 600, 110), fill=(20, 100, 220), width=1)
    encoded = encode_vision_image(_crop(picture), allow_jpeg=False)
    assert encoded["encoding"] == "png" and encoded["pixel_exact"]
    assert _picture(encoded).tobytes() == picture.tobytes()


def test_large_photographic_input_uses_high_quality_jpeg_and_byte_cap():
    randomizer = random.Random(17)
    picture = Image.frombytes("RGB", (600, 400), randomizer.randbytes(600 * 400 * 3))
    encoded = encode_vision_image(_crop(picture), max_bytes=220_000)
    assert encoded["encoding"] == "jpeg" and encoded["bytes"] <= 220_000
    assert encoded["pixels"] <= 600 * 400
    # Even byte-constrained inputs retain full chroma resolution (4:4:4).
    jpeg = Image.open(BytesIO(base64.b64decode(encoded["image"].split(",", 1)[1])))
    assert all(component[1:3] == (1, 1) for component in jpeg.layer)


def test_jpeg_encoder_failure_retains_the_lossless_input(monkeypatch):
    picture = Image.new("RGB", (200, 100), (30, 100, 160))
    crop = _crop(picture)
    original = Image.Image.save

    def failing_jpeg(self, fp, format=None, **kwargs):
        if format == "JPEG":
            raise OSError("codec unavailable")
        return original(self, fp, format=format, **kwargs)

    monkeypatch.setattr(Image.Image, "save", failing_jpeg)
    encoded = encode_vision_image(crop)
    assert encoded["encoding"] == "png" and _picture(encoded).tobytes() == picture.tobytes()
