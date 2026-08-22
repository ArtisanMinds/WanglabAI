import base64
import math
import ipaddress
import socket
from decimal import Decimal
from io import BytesIO
from typing import Any, Optional, Union, Tuple
from urllib.parse import urlparse

import httpx
from PIL import Image
from fastapi import HTTPException, Request
from pydantic import BaseModel

from open_webui.config import (
    USAGE_CALCULATE_DEFAULT_TOKEN_PRICE,
    USAGE_CALCULATE_DEFAULT_REQUEST_PRICE,
)
from open_webui.models.chats import Chats
from open_webui.models.credits import Credits
from open_webui.models.models import Models, ModelModel


DEFAULT_NO_CREDIT_MESSAGE_ZH = "余额不足，请联系管理员"
DEFAULT_NO_CREDIT_MESSAGE_EN = (
    "Insufficient balance. Please contact the administrator."
)


def _coerce_dict(value: Any) -> dict:
    if isinstance(value, BaseModel):
        return value.model_dump(exclude_none=True)
    if isinstance(value, dict):
        return value
    return {}


def _iter_locale_candidates(
    request: Optional[Request] = None, metadata: Optional[dict] = None
) -> list[str]:
    locales: list[str] = []

    if request is not None:
        accept_language = request.headers.get("accept-language", "")
        locales.extend(
            part.split(";")[0].strip().lower().replace("_", "-")
            for part in accept_language.split(",")
            if part.strip()
        )

    metadata = _coerce_dict(metadata)
    for key in ("locale", "language", "lang"):
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            locales.append(value.strip().lower().replace("_", "-"))

    return locales


def get_no_credit_message(
    request: Optional[Request] = None, metadata: Optional[dict] = None
) -> str:
    for locale in _iter_locale_candidates(request=request, metadata=metadata):
        if locale.startswith("zh") or "chinese" in locale or "中文" in locale:
            return DEFAULT_NO_CREDIT_MESSAGE_ZH
        if locale:
            return DEFAULT_NO_CREDIT_MESSAGE_EN

    return DEFAULT_NO_CREDIT_MESSAGE_ZH


def get_model_price(
    model: Optional[ModelModel] = None,
) -> Tuple[Decimal, Decimal, Decimal, Decimal]:
    """
    Returns (prompt_price, completion_price, minimum_credit, request_price).
    Token prices are per 1M tokens.  request_price is per call.
    When request_price > 1e-6, per-call pricing overrides token pricing.
    """
    zero = Decimal(0)
    # no model provided
    if not model or not isinstance(model, ModelModel):
        return (
            Decimal(USAGE_CALCULATE_DEFAULT_TOKEN_PRICE.value),
            Decimal(USAGE_CALCULATE_DEFAULT_TOKEN_PRICE.value),
            zero,
            Decimal(USAGE_CALCULATE_DEFAULT_REQUEST_PRICE.value),
        )
    # base model
    if model.base_model_id:
        base_model = Models.get_model_by_id(model.base_model_id)
        if base_model:
            return get_model_price(base_model)
    # model price
    model_price = model.price or {}
    return (
        Decimal(
            model_price.get("prompt_price", USAGE_CALCULATE_DEFAULT_TOKEN_PRICE.value)
        ),
        Decimal(
            model_price.get(
                "completion_price", USAGE_CALCULATE_DEFAULT_TOKEN_PRICE.value
            )
        ),
        Decimal(model_price.get("minimum_credit", 0)),
        Decimal(
            model_price.get(
                "request_price", USAGE_CALCULATE_DEFAULT_REQUEST_PRICE.value
            )
        ),
    )


def is_free_request(model_price: list, form_data: dict) -> bool:
    # Per-call pricing: request_price is the 4th element
    if len(model_price) >= 4 and float(model_price[3]) > 1e-6:
        return False
    # Check prompt_price and completion_price
    is_free_model = (
        float(model_price[0]) + float(model_price[1]) <= 0
        if len(model_price) >= 2
        else sum(float(price) for price in model_price) <= 0
    )
    return is_free_model


def check_credit_by_user_id(
    user_id: str,
    form_data: dict,
    request: Optional[Request] = None,
) -> None:
    form_data = _coerce_dict(form_data)

    # A negative ledger is never a valid state for a new request, including a
    # locally free model.  The historical free-model fast path below must not
    # turn an overdraft into an unlimited bypass.
    ensure_nonnegative_credit(
        user_id=user_id,
        request=request,
        metadata=_coerce_dict(form_data.get("metadata")) or form_data,
    )

    # load model
    model_id = form_data.get("model") or form_data.get("model_id") or ""
    model = Models.get_model_by_id(model_id)
    (
        prompt_price,
        completion_price,
        minimum_credit,
        request_price,
    ) = get_model_price(model)
    # check for free
    if is_free_request(
        model_price=[prompt_price, completion_price, minimum_credit, request_price],
        form_data=form_data,
    ):
        return

    # Hard subscription expiry check:
    # If user has a subscription record and it is expired, block regardless of balance.
    # Users without any subscription (e.g. supervisors with manual balance) are allowed.
    import time
    from open_webui.models.subscriptions import UserSubscriptions
    sub = UserSubscriptions.get_subscription_by_user_id(user_id=user_id)
    if sub and sub.ends_at <= int(time.time()):
        metadata = _coerce_dict(form_data.get("metadata")) or form_data
        no_credit_message = get_no_credit_message(request=request, metadata=metadata)
        if isinstance(metadata, dict) and metadata:
            chat_id = metadata.get("chat_id")
            message_id = metadata.get("message_id") or metadata.get("id")
            if chat_id and message_id:
                Chats.upsert_message_to_chat_by_id_and_message_id(
                    chat_id,
                    message_id,
                    {"error": {"content": no_credit_message}},
                )
        raise HTTPException(status_code=403, detail=no_credit_message)

    # load credit
    metadata = _coerce_dict(form_data.get("metadata")) or form_data
    no_credit_message = get_no_credit_message(request=request, metadata=metadata)
    credit = Credits.init_credit_by_user_id(user_id=user_id)
    # check for credit
    if credit is None or credit.credit <= 0 or credit.credit < minimum_credit:
        if isinstance(metadata, dict) and metadata:
            chat_id = metadata.get("chat_id")
            message_id = metadata.get("message_id") or metadata.get("id")
            if chat_id and message_id:
                Chats.upsert_message_to_chat_by_id_and_message_id(
                    chat_id,
                    message_id,
                    {"error": {"content": no_credit_message}},
                )
        raise HTTPException(status_code=403, detail=no_credit_message)


def ensure_nonnegative_credit(
    user_id: str,
    *,
    request: Optional[Request] = None,
    metadata: Optional[dict] = None,
) -> None:
    """Reject an already-overdrawn wallet before any provider request.

    DSH-native turns do not use OpenWebUI's legacy ``check_credit`` path, and
    New API-backed models may have no local price at all.  This narrow gate is
    therefore shared by both surfaces: it enforces the requested invariant
    without guessing a local cost or blocking a zero-balance free model.
    """

    credit = Credits.get_credit_by_user_id(user_id=user_id)
    if credit is None:
        return
    try:
        negative = Decimal(str(credit.credit)) < 0
    except (ArithmeticError, TypeError, ValueError):
        negative = False
    if not negative:
        return
    metadata = _coerce_dict(metadata)
    message = get_no_credit_message(request=request, metadata=metadata)
    chat_id = metadata.get("chat_id")
    message_id = metadata.get("message_id") or metadata.get("id")
    if chat_id and message_id:
        Chats.upsert_message_to_chat_by_id_and_message_id(
            chat_id,
            message_id,
            {"error": {"content": message}},
        )
    raise HTTPException(status_code=403, detail=message)


class ImageURL(BaseModel):
    url: str
    detail: str


# ---------------------------------------------------------------------------
# SSRF protection for remote image fetching
# ---------------------------------------------------------------------------

_BLOCKED_HOSTS = {
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
    "::1",
    "metadata.google.internal",
    "169.254.169.254",
}

_BLOCKED_NETWORKS = [
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
]

_MAX_REMOTE_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB


def _is_safe_remote_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            return False
        host = parsed.hostname
        if not host:
            return False
        host_l = host.lower()
        if host_l in _BLOCKED_HOSTS:
            return False

        def _is_blocked_ip(ip) -> bool:
            return any(ip in network for network in _BLOCKED_NETWORKS)

        try:
            ip = ipaddress.ip_address(host_l)
            if _is_blocked_ip(ip):
                return False
        except ValueError:
            for info in socket.getaddrinfo(host, None):
                ip_str = info[4][0]
                try:
                    ip = ipaddress.ip_address(ip_str)
                except ValueError:
                    continue
                if _is_blocked_ip(ip):
                    return False
        return True
    except Exception:
        return False


def _download_remote_image_bytes(url: str) -> bytes:
    timeout = httpx.Timeout(10.0, connect=5.0)
    with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
        with client.stream("GET", url) as response:
            if not response.is_success:
                raise HTTPException(status_code=400, detail="Failed to download image")
            content_length = response.headers.get("content-length")
            if content_length:
                try:
                    if int(content_length) > _MAX_REMOTE_IMAGE_BYTES:
                        raise HTTPException(status_code=400, detail="Image too large")
                except ValueError:
                    pass
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > _MAX_REMOTE_IMAGE_BYTES:
                    raise HTTPException(status_code=400, detail="Image too large")
            return bytes(data)


def calculate_image_token(model_id: str, image: ImageURL) -> int:
    if not image or not image.url:
        return 0

    base_tokens = 85

    if image.detail == "low":
        return 85

    if image.detail == "auto" or not image.detail:
        image.detail = "high"

    tile_tokens = 170

    if model_id.find("gpt-4o-mini") != -1:
        tile_tokens = 5667
        base_tokens = 2833

    if model_id.find("gemini") != -1 or model_id.find("claude") != -1:
        return 3 * base_tokens

    if image.url.startswith("http"):
        if not _is_safe_remote_url(image.url):
            return base_tokens + tile_tokens
        try:
            image_bytes = _download_remote_image_bytes(image.url)
        except Exception:
            return base_tokens + tile_tokens
    else:
        if "," in image.url:
            image_data = image.url.split(",", 1)[1]
        else:
            from open_webui.utils.files import get_image_base64_from_url

            image_data = get_image_base64_from_url(image.url)
            if not image_data:
                return base_tokens + tile_tokens
            if "," in image_data:
                image_data = image_data.split(",", 1)[1]
        image_bytes = base64.b64decode(image_data.encode("utf-8"))

    try:
        img = Image.open(BytesIO(image_bytes))
    except Exception:
        return base_tokens + tile_tokens
    width, height = img.size

    short_side = width
    other_side = height

    scale = 1.0

    if height < short_side:
        short_side = height
        other_side = width

    if short_side > 768:
        scale = short_side / 768
        short_side = 768

    other_side = math.ceil(other_side / scale)

    tiles = (short_side + 511) / 512 * ((other_side + 511) / 512)

    return math.ceil(tiles * tile_tokens + base_tokens)


def check_amount(amount: float, amount_control: str) -> bool:
    if not amount_control:
        return True
    checks = amount_control.split(",")
    for check in checks:
        values = check.strip().split("-")
        if len(values) == 2:
            if float(values[0].strip()) <= amount <= float(values[1].strip()):
                return True
        if len(values) == 1:
            if float(values[0].strip()) == amount:
                return True
    return False
