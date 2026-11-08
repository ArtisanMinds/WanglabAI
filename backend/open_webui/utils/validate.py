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


async def assert_public_http_url(url: str) -> None:
    """Reject URLs that could make the server reach a non-public address.

    Used before server-side fetches of caller-influenced URLs (user webhooks,
    OAuth profile pictures).  Mirrors OpenWebUI's ``validate_url`` guard
    (02b2a391e, 435efa31c, e7ba8978c): http(s) only, no parser-confusing
    characters, and every resolved address must be globally routable.
    Callers must also disable redirect following so the check stays
    authoritative.
    """
    import asyncio
    import ipaddress
    import socket
    from urllib.parse import urlsplit

    if not isinstance(url, str) or not url:
        raise ValueError("Invalid URL")
    # urlsplit and aiohttp/requests disagree on these, e.g.
    # http://127.0.0.1\@1.1.1.1 is parsed as 1.1.1.1 but connects to 127.0.0.1.
    if any(ch in url for ch in ("\\", "\t", "\n", "\r", " ")):
        raise ValueError("Invalid URL")

    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Invalid URL")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as error:
        raise ValueError("Invalid URL") from error

    host = parsed.hostname.strip("[]").lower()
    if host == "localhost" or host.endswith(".localhost"):
        raise ValueError("URL resolves to a non-public address")

    def _is_public(value: str) -> bool:
        address = ipaddress.ip_address(value.split("%", 1)[0])
        mapped = getattr(address, "ipv4_mapped", None)
        if mapped is not None:
            address = mapped
        return address.is_global and not address.is_multicast

    try:
        ipaddress.ip_address(host)
        candidates = [host]
    except ValueError:
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(
                host, port, type=socket.SOCK_STREAM
            )
        except (OSError, UnicodeError) as error:
            raise ValueError("URL host could not be resolved") from error
        candidates = [info[4][0] for info in infos]

    if not candidates or not all(_is_public(value) for value in candidates):
        raise ValueError("URL resolves to a non-public address")
