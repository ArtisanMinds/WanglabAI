"""Validation utilities for user-supplied input."""

# Known static asset paths used as default profile images
_ALLOWED_STATIC_PATHS = (
    "/user.png",
    "/static/favicon.png",
)

PROFILE_IMAGE_ALLOWED_MIME_TYPES = {
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
}


def validate_profile_image_url(url: str) -> str:
    """
    Pydantic-compatible validator for profile image URLs.

    Allowed formats:
    - Empty string (falls back to default avatar)
    - data:image/* URIs (base64-encoded uploads from the frontend)
    - Known static asset paths (/user.png, /static/favicon.png)

    Returns the url unchanged if valid, raises ValueError otherwise.
    """
    if not url:
        return url

    if any(
        url.startswith(f"data:{mime_type};base64,")
        for mime_type in PROFILE_IMAGE_ALLOWED_MIME_TYPES
    ):
        return url

    if url in _ALLOWED_STATIC_PATHS:
        return url

    # Legacy URLs (e.g. Gravatar) — reset to default avatar
    if url.startswith("http://") or url.startswith("https://"):
        return "/user.png"

    raise ValueError(
        "Invalid profile image URL: only data URIs and default avatars are allowed."
    )
