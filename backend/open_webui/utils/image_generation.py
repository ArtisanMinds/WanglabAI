"""Native image routes and the shared single-image size controls."""

import base64
import binascii
import math
import re
from io import BytesIO
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

from PIL import Image, UnidentifiedImageError
from open_webui.env import AIOHTTP_CLIENT_TIMEOUT


IMAGE_RESOLUTIONS = ("1K", "2K", "4K")
DEFAULT_IMAGE_RESOLUTIONS = IMAGE_RESOLUTIONS[:1]
IMAGE_ASPECT_RATIOS = ("auto", "1:1", "3:2", "2:3", "4:3", "3:4", "16:9", "9:16")
DEFAULT_IMAGE_OPTIONS = {"resolution": "1K", "aspectRatio": "auto"}
# Image APIs return a completed image, with no text deltas while it is rendering.
# Preserve an operator's HTTP deadline; bound otherwise-unlimited generation.
IMAGE_GENERATION_TIMEOUT_SECONDS = AIOHTTP_CLIENT_TIMEOUT or 15 * 60
IMAGE_RELAY_TIMEOUT_MS = (IMAGE_GENERATION_TIMEOUT_SECONDS + 60) * 1000


def image_model_family(model_id: object) -> Optional[str]:
    name = re.sub(r"\s+", "-", str(model_id or "").strip().lower())
    name = name.rsplit("/", 1)[-1]
    # This gateway model only accepts /images/generations and /images/edits.
    # Explicit image_api metadata can still select a different provider route.
    if name == "nano-banana-2.1":
        return "openai"
    if name.startswith(("gpt-image-", "seedream-", "doubao-seedream-")):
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


def image_generation_catalog(model: Optional[dict] = None) -> dict:
    """Default image models to 1K and aspect selection, preserving explicit settings."""
    model = model or {}
    meta = (model.get("info") or {}).get("meta") or model.get("meta") or {}
    capabilities = {**(model.get("capabilities") or {}), **(meta.get("capabilities") or {})}
    image_model = capabilities.get("is_image_model") is True
    configured = capabilities.get("image_resolutions")
    if not isinstance(configured, list):
        configured = DEFAULT_IMAGE_RESOLUTIONS
    qualities = [value for value in IMAGE_RESOLUTIONS if value in configured] or list(DEFAULT_IMAGE_RESOLUTIONS)
    model_id = model.get("catalogModelId") or meta.get("catalogModelId") or model.get("id")
    if model_id == "gpt-image-2.6-flare":
        qualities = [value for value in qualities if value != "4K"] or ["2K"]
    quality_enabled = capabilities.get("image_quality_selection", True) is not False
    aspect_enabled = capabilities.get("image_aspect_ratio_selection", True) is not False
    return {
        "resolutions": qualities if image_model and quality_enabled else [],
        "aspectRatios": list(IMAGE_ASPECT_RATIOS) if image_model and aspect_enabled else [],
    }


def normalize_image_options(value: object = None, *, model: Optional[dict] = None) -> dict[str, str]:
    if value is None:
        value = DEFAULT_IMAGE_OPTIONS
    if not isinstance(value, dict):
        raise ValueError("Image options must be an object")
    resolution = str(value.get("resolution", "1K")).upper()
    aspect_ratio = str(value.get("aspectRatio", "auto"))
    if resolution not in IMAGE_RESOLUTIONS:
        raise ValueError("Image quality must be 1K, 2K or 4K")
    if aspect_ratio not in IMAGE_ASPECT_RATIOS:
        raise ValueError("Unsupported image aspect ratio")
    if model is not None:
        choices = image_generation_catalog(model)
        if resolution not in choices["resolutions"]:
            lower = [value for value in choices["resolutions"]
                     if IMAGE_RESOLUTIONS.index(value) <= IMAGE_RESOLUTIONS.index(resolution)]
            resolution = lower[-1] if lower else next(iter(choices["resolutions"]), DEFAULT_IMAGE_OPTIONS["resolution"])
        if aspect_ratio not in choices["aspectRatios"]:
            aspect_ratio = DEFAULT_IMAGE_OPTIONS["aspectRatio"]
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
    # the selected pixel budget and both edges divisible by 16 pixels.
    width, height = map(int, ratio.split(":"))
    scale = {"1K": 1024, "2K": 2048, "4K": 4096}[options["resolution"]]
    return f"{round(scale * math.sqrt(width / height) / 16) * 16}x{round(scale * math.sqrt(height / width) / 16) * 16}"
