"""Make unsupported HEIC/AVIF prompt copies readable by native DSH admission.

No file is written or resized. Supported image bytes remain authoritative; Pi
continues to own normalization and each account's request-image projection.
"""

import base64
import binascii
import io

from open_webui.utils.upload_limits import MAX_UPLOAD_BYTES, MAX_COMPOSER_FILES


CONVERTIBLE_IMAGE_MEDIA_TYPES = frozenset({"image/heic", "image/heif", "image/avif"})
_HEIC_BRANDS = frozenset({b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs"})
_AVIF_BRANDS = frozenset({b"avif", b"avis"})
# Match attachment-local's existing intrinsic admission bounds, not the smaller
# normalized-store or personal reading budgets. These never downsize the copy.
_MAX_IMAGE_PIXELS = 64_000_000
_MAX_IMAGE_DIMENSION = 8192


class NativeImageNormalizationError(ValueError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__("Native prompt image cannot be decoded or exceeds attachment limits")


def _container(header: bytes) -> str | None:
    if len(header) < 16 or header[4:8] != b"ftyp":
        return None
    size = int.from_bytes(header[:4], "big")
    if size < 16 or size % 4:
        return None
    brands = {header[8:12]}
    brands.update(header[offset:offset + 4] for offset in range(16, min(size, len(header)) - 3, 4))
    if brands & _AVIF_BRANDS:
        return "avif"
    if brands & _HEIC_BRANDS:
        return "heic"
    return None


def _image_container(part: dict) -> str | None:
    data = part.get("data")
    if not isinstance(data, str):
        return None
    try:
        # _prompt_content has already canonicalized/limited base64. Peek only
        # at the ftyp box; normal JPEG/PNG takes no raster decoder or thread.
        return _container(base64.b64decode(data[:384], validate=True))
    except (binascii.Error, ValueError):
        return None


def native_prompt_images_need_conversion(content: list[dict]) -> bool:
    return any(part.get("type") == "image" and (
        part.get("mediaType") in CONVERTIBLE_IMAGE_MEDIA_TYPES or _image_container(part) is not None
    ) for part in content)


def _check_dimensions(size: tuple[int, int]) -> None:
    width, height = size
    if width <= 0 or height <= 0:
        raise NativeImageNormalizationError("INVALID_IMAGE")
    if width * height > _MAX_IMAGE_PIXELS:
        raise NativeImageNormalizationError("IMAGE_TOO_MANY_PIXELS")
    if max(width, height) > _MAX_IMAGE_DIMENSION:
        raise NativeImageNormalizationError("IMAGE_DIMENSION_TOO_LARGE")


class _BoundedPng(io.BytesIO):
    def __init__(self, maximum: int):
        super().__init__()
        self.maximum = maximum

    def write(self, data: bytes) -> int:
        if self.tell() + len(data) > self.maximum:
            raise NativeImageNormalizationError("IMAGE_TOO_LARGE")
        return super().write(data)


def _compatible_png(raw: bytes, container: str, maximum: int) -> bytes:
    from PIL import Image, ImageOps

    if container == "heic":
        import pillow_heif

        decoded = pillow_heif.open_heif(raw, convert_hdr_to_8bit=True)
        _check_dimensions(decoded.size)  # Header-only size check before raster decode.
        image = decoded.to_pillow()  # libheif applies HEIF orientation/transforms.
    else:
        image = Image.open(io.BytesIO(raw), formats=["AVIF"])
        _check_dimensions(image.size)
    with image:
        image.load()
        oriented = ImageOps.exif_transpose(image)
        try:
            _check_dimensions(oriented.size)
            # PNG preserves the intrinsic raster and its alpha plane. This is
            # format compatibility, not the personal 320/480/640 projection.
            with _BoundedPng(maximum) as output:
                oriented.save(output, format="PNG")
                return output.getvalue()
        finally:
            if oriented is not image:
                oriented.close()


def normalize_native_prompt_images(
    content: list[dict],
    *,
    max_image_bytes: int = MAX_UPLOAD_BYTES,
    max_prompt_image_bytes: int = MAX_UPLOAD_BYTES * MAX_COMPOSER_FILES,
) -> list[dict]:
    """Convert validated prompt wire copies; run off the admission event loop.

    Raises the existing native attachment reasons; callers return the existing
    localized prompt error and leave originals and the user's draft intact.
    """
    result = []
    total = 0
    for part in content:
        if part.get("type") != "image":
            result.append(part)
            continue
        container = _image_container(part)
        if container is None:
            if part.get("mediaType") in CONVERTIBLE_IMAGE_MEDIA_TYPES:
                raise NativeImageNormalizationError("UNSUPPORTED_IMAGE_TYPE")
            total += len(part["data"].rstrip("=")) * 3 // 4
            result.append(part)
        else:
            try:
                raw = base64.b64decode(part["data"], validate=True)
                if len(raw) > max_image_bytes:
                    raise NativeImageNormalizationError("IMAGE_TOO_LARGE")
                png = _compatible_png(raw, container, max_image_bytes)
            except NativeImageNormalizationError:
                raise
            except Exception as error:
                raise NativeImageNormalizationError("INVALID_IMAGE") from error
            total += len(png)
            result.append({**part, "mediaType": "image/png", "data": base64.b64encode(png).decode("ascii")})
        if total > max_prompt_image_bytes:
            raise NativeImageNormalizationError("IMAGES_TOO_LARGE")
    return result
