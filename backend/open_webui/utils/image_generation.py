"""Native image routes and the shared single-image size controls."""

import base64
import binascii
import math
import re
from io import BytesIO
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

from PIL import Image, UnidentifiedImageError


IMAGE_RESOLUTIONS = ("1K", "2K")
IMAGE_ASPECT_RATIOS = ("auto", "1:1", "3:2", "2:3", "4:3", "3:4", "16:9", "9:16")
DEFAULT_IMAGE_OPTIONS = {"resolution": "1K", "aspectRatio": "auto"}


def image_model_family(model_id: object) -> Optional[str]:
    name = re.sub(r"\s+", "-", str(model_id or "").strip().lower())
    name = name.rsplit("/", 1)[-1]
    if name.startswith("gpt-image-"):
        return "openai"
    if name.startswith("nano-banana-") or (name.startswith("gemini-") and "image" in name):
        return "gemini"
    if name == "grok-image" or name.startswith("grok-imagine-image"):
        return "xai"
    return None


def image_generation_protocol(model: dict, upstream_model: str = "") -> Optional[str]:
    meta = (model.get("info") or {}).get("meta") or model.get("meta") or {}
    explicit = meta.get("image_api")
    if explicit is not None:
        if explicit not in {"openai", "gemini", "xai"}:
            raise ValueError("Unsupported image API")
        return explicit
    for name in (upstream_model, model.get("catalogModelId"), meta.get("catalogModelId"), model.get("id")):
        family = image_model_family(name)
        if family:
            return family
    return None


def normalize_image_options(value: object = None) -> dict[str, str]:
    if value is None:
        return dict(DEFAULT_IMAGE_OPTIONS)
    if not isinstance(value, dict):
        raise ValueError("Image options must be an object")
    resolution = str(value.get("resolution", "1K")).upper()
    aspect_ratio = str(value.get("aspectRatio", "auto"))
    if resolution not in IMAGE_RESOLUTIONS:
        raise ValueError("Image resolution must be 1K or 2K")
    if aspect_ratio not in IMAGE_ASPECT_RATIOS:
        raise ValueError("Unsupported image aspect ratio")
    return {"resolution": resolution, "aspectRatio": aspect_ratio}


def image_api_base(url: str, version: str = "v1") -> str:
    """Replace a configured API version while preserving gateway prefixes."""
    parts = urlsplit(str(url or "").strip())
    path = re.sub(r"/(?:v1|v1beta)(?:/openai)?$", "", parts.path.rstrip("/"))
    return urlunsplit((parts.scheme, parts.netloc, f"{path}/{version}", parts.query, ""))


def image_api_url(base: str, resource: str, version: str = "v1") -> str:
    parts = urlsplit(image_api_base(base, version))
    return urlunsplit((parts.scheme, parts.netloc, f"{parts.path}/{resource}", parts.query, ""))


def image_prompt_and_references(messages: object) -> tuple[str, list[str]]:
    """Flatten the prepared image exchange for APIs taking prompt + references."""
    if not isinstance(messages, list):
        raise ValueError("Image prompt is required")
    current_index = next((index for index in range(len(messages) - 1, -1, -1)
                          if isinstance(messages[index], dict) and messages[index].get("role") == "user"), None)
    if current_index is None:
        raise ValueError("Image prompt is required")
    prompts, images = [], []
    current_prompt = ""
    for index, message in enumerate(messages[:current_index + 1]):
        if not isinstance(message, dict) or message.get("role") not in {"user", "assistant"}:
            continue
        content = message.get("content", "")
        parts = [{"type": "text", "text": content}] if isinstance(content, str) else content
        texts = []
        for part in parts or []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text":
                texts.append(str(part.get("text") or "").strip())
            elif part.get("type") == "image_url":
                image = part.get("image_url")
                url = image.get("url") if isinstance(image, dict) else image
                if isinstance(url, str) and url and url not in images:
                    images.append(url)
        text = "\n".join(filter(None, texts)).strip()
        if index == current_index:
            current_prompt = text
        if text:
            label = "Current user prompt" if index == current_index else (
                "Previous user prompt" if message["role"] == "user" else "Previous model output"
            )
            prompts.append((label, text))
    if not current_prompt:
        raise ValueError("Image prompt is required")
    prompt = current_prompt if len(prompts) == 1 else "\n\n".join(
        f"{label}:\n{text}" for label, text in prompts
    )
    return prompt, images


def decode_image_reference(url: str) -> tuple[str, bytes]:
    match = re.fullmatch(r"data:(image/(?:png|jpeg|webp|gif));base64,(.+)", url, re.DOTALL)
    if not match:
        raise ValueError("Reference images must be loaded from the server before generation")
    try:
        data = base64.b64decode(match.group(2), validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError("Invalid image reference") from error
    if not data or len(data) > 50 * 1024 * 1024:
        raise ValueError("Invalid image reference size")
    return match.group(1), data


def resolve_image_aspect_ratio(options: dict, references: list[str]) -> str:
    """Auto follows the latest supplied reference, or starts with a square."""
    ratio = options["aspectRatio"]
    if ratio != "auto":
        return ratio
    if not references:
        return "1:1"
    _, data = decode_image_reference(references[-1])
    try:
        with Image.open(BytesIO(data)) as image:
            target = image.width / image.height
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
        raise ValueError("Unable to read the reference image dimensions") from error
    def distance(candidate):
        width, height = map(int, candidate.split(":"))
        return abs(math.log((width / height) / target))
    return min(IMAGE_ASPECT_RATIOS[1:], key=distance)


def openai_image_size(options: dict, ratio: str) -> str:
    # GPT Image uses explicit pixels, not a resolution field. Keep roughly
    # 1 or 4 megapixels and both edges divisible by its required 16 pixels.
    width, height = map(int, ratio.split(":"))
    scale = 1024 if options["resolution"] == "1K" else 2048
    return f"{round(scale * math.sqrt(width / height) / 16) * 16}x{round(scale * math.sqrt(height / width) / 16) * 16}"


def image_generation_catalog() -> dict:
    return {"resolutions": list(IMAGE_RESOLUTIONS), "aspectRatios": list(IMAGE_ASPECT_RATIOS)}
