import json
import logging
import time
from decimal import Decimal
from typing import Any, List, Optional, Union, Tuple

import tiktoken
from fastapi import HTTPException
from tiktoken import Encoding

from open_webui.config import (
    CREDIT_NO_CHARGE_EMPTY_RESPONSE,
    USAGE_CALCULATE_MINIMUM_COST,
)
from open_webui.env import GLOBAL_LOG_LEVEL
from open_webui.models.credits import AddCreditForm, Credits, SetCreditFormDetail
from open_webui.models.models import Models
from open_webui.models.users import UserModel
from open_webui.utils.credit.models import CompletionUsage, ChatCompletion, ChatCompletionChunk
from open_webui.utils.credit.utils import get_model_price
from open_webui.utils.new_api_billing import NEW_API_BILLING_PENDING

logger = logging.getLogger(__name__)
logger.setLevel(GLOBAL_LOG_LEVEL)


_UPSTREAM_TOTAL_PRICE_KEYS = ("total_price", "total_cost", "cost")


def _nonnegative_decimal(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except (ArithmeticError, TypeError, ValueError):
        return None
    if not result.is_finite() or result < 0:
        return None
    return result


class ApproximateEncoding:
    """Reversible offline fallback for context sizing and local usage estimates."""

    def encode(self, text: str, *args, **kwargs) -> list[str]:
        value = str(text or "")
        tokens: list[str] = []
        ascii_buffer = ""

        for character in value:
            if ord(character) < 128:
                ascii_buffer += character
                if len(ascii_buffer) == 4:
                    tokens.append(ascii_buffer)
                    ascii_buffer = ""
            else:
                if ascii_buffer:
                    tokens.append(ascii_buffer)
                    ascii_buffer = ""
                tokens.append(character)

        if ascii_buffer:
            tokens.append(ascii_buffer)
        return tokens

    def decode(self, tokens: list[str], *args, **kwargs) -> str:
        return "".join(tokens)


APPROXIMATE_ENCODING = ApproximateEncoding()


class Calculator:
    """
    Usage Calculator
    """

    def __init__(self) -> None:
        self._encoder = {}

    def get_encoder(
        self,
        model_id: str,
        model_prefix_to_remove: str = "",
        default_model_for_encoding: str = "gpt-4o",
        allow_download: bool = True,
    ) -> Union[Encoding, ApproximateEncoding]:
        model_id_ops = model_id
        if model_prefix_to_remove and model_id.startswith(model_prefix_to_remove):
            model_id_ops = model_id[len(model_prefix_to_remove) :]

        if model_id_ops in self._encoder:
            return self._encoder[model_id_ops]

        if not allow_download:
            return APPROXIMATE_ENCODING

        try:
            encoder = tiktoken.encoding_for_model(model_id_ops)
        except KeyError:
            encoder = self.get_encoder(
                default_model_for_encoding,
                allow_download=allow_download,
            )
        except Exception as err:
            logger.warning(
                "Unable to load tiktoken encoding for %s; using offline estimate: %s",
                model_id_ops,
                err,
            )
            encoder = APPROXIMATE_ENCODING

        self._encoder[model_id_ops] = encoder
        return encoder

    def calculate_usage(
        self,
        cached_usage: CompletionUsage,
        model_id: str,
        messages: List[dict],
        response: Union[ChatCompletion, ChatCompletionChunk],
        model_prefix_to_remove: str = "",
        default_model_for_encoding: str = "gpt-4o",
    ) -> Tuple[bool, CompletionUsage]:
        try:
            # use provider/New API usage only; local token estimation is disabled
            if response.usage is not None:
                return True, response.usage

            # A missing provider usage is represented by empty buckets with no
            # total.  The caller must not infer a total or charge from this.
            return False, CompletionUsage(prompt_tokens=0, completion_tokens=0)
        except Exception as err:
            logger.exception("[calculate_usage] failed: %s", err)
            raise err


calculator = Calculator()


class CreditDeduct:
    """
    Deduct Credit

    Must be used as following, so __exit__ will be called on exit

    with CreditDeduct(xxx) as credit_deduct:
        credit_deduct.run(xxx)
    """

    def __init__(
        self,
        user: UserModel,
        model_id: str,
        body: dict,
        is_stream: bool,
        idempotency_key: Optional[str] = None,
    ) -> None:
        self.is_error = False
        self.empty_no_cost = CREDIT_NO_CHARGE_EMPTY_RESPONSE.value
        self.remote_id = ""
        self.user = user
        self.model_id = model_id
        self.model = Models.get_model_by_id(self.model_id)
        self.body = body
        self.is_stream = is_stream
        self.idempotency_key = idempotency_key
        self.usage = CompletionUsage(prompt_tokens=0, completion_tokens=0)
        (
            self._prompt_unit_price,
            self._completion_unit_price,
            _,  # minimum_credit
            self._request_unit_price,
        ) = get_model_price(model=self.model)
        self.is_official_usage = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_val or self.is_error:
            return
        # A New API receipt is written asynchronously.  Do not create a
        # zero-value CreditLog while the receipt is pending: CreditLog uses
        # the same idempotency key for the eventual authoritative settlement,
        # so a provisional row would permanently suppress the real charge
        # after reconciliation. Provider-side prices are retained in usage
        # metadata for audit, but are not billable while the New API receipt
        # is pending.
        if self.new_api_billing_pending:
            logger.info(
                "[credit_deduct] New API billing pending; deferring settlement: %s",
                self.idempotency_key,
            )
            return
        upstream_key, upstream_price = self.upstream_price
        usage_source = self.usage.model_dump(exclude_unset=True, exclude_none=True).get(
            "new_api_billing_source"
        )
        _credit, created = Credits.add_credit_by_user_id_once(
            form_data=AddCreditForm(
                user_id=self.user.id,
                amount=Decimal(-self.total_price),
                idempotency_key=self.idempotency_key,
                detail=SetCreditFormDetail(
                    usage={
                        **self.usage_with_cost,
                        "prompt_unit_price": float(self.prompt_unit_price),
                        "completion_unit_price": float(self.completion_unit_price),
                        "request_unit_price": float(self._request_unit_price),
                        "price_source": (
                            "new_api"
                            if usage_source == "new_api"
                            else ("upstream" if upstream_price is not None else "local")
                        ),
                        "upstream_price_key": upstream_key,
                        "is_calculate": False,
                        "is_official_usage": self.is_official_usage,
                        "is_empty_response": self.is_empty_response,
                        "empty_no_cost": self.empty_no_cost,
                        "new_api_billing_pending": self.new_api_billing_pending,
                    },
                    api_params={
                        "model": (
                            self.model.model_dump(exclude_unset=True, exclude_none=True)
                            if self.model
                            else {"id": self.model_id}
                        ),
                        "is_stream": self.is_stream,
                    },
                    desc=f"updated by {self.__class__.__name__}",
                ),
            )
        )
        if not created:
            logger.info(
                "[credit_deduct] settlement already applied: %s",
                self.idempotency_key,
            )
            return
        logger.info(
            "[credit_deduct] user: %s; model: %s; tokens: %d %d; cost: %s",
            self.user.name,
            self.model_id,
            self.usage.prompt_tokens,
            self.usage.completion_tokens,
            self.total_price,
        )

    @property
    def is_empty_response(self) -> bool:
        return self.usage.completion_tokens <= 0

    @property
    def prompt_unit_price(self) -> Decimal:
        return self._prompt_unit_price

    @property
    def prompt_cache_unit_price(self) -> Decimal:
        return self._prompt_unit_price

    @property
    def completion_unit_price(self) -> Decimal:
        return self._completion_unit_price

    @property
    def prompt_price(self) -> Decimal:
        if self.is_error or (self.is_empty_response and self.empty_no_cost):
            return Decimal(0)
        return self._prompt_unit_price * self.usage.prompt_tokens / 1000 / 1000

    @property
    def completion_price(self) -> Decimal:
        if self.is_error or (self.is_empty_response and self.empty_no_cost):
            return Decimal(0)
        return self._completion_unit_price * self.usage.completion_tokens / 1000 / 1000

    @property
    def request_price(self) -> Decimal:
        if self.is_error or (self.is_empty_response and self.empty_no_cost):
            return Decimal(0)
        return self._request_unit_price

    @property
    def upstream_price(self) -> tuple[Optional[str], Optional[Decimal]]:
        usage = self.usage.model_dump(exclude_unset=True, exclude_none=True)
        for key in _UPSTREAM_TOTAL_PRICE_KEYS:
            price = _nonnegative_decimal(usage.get(key))
            if price is not None:
                return key, price
        return None, None

    @property
    def locally_calculated_price(self) -> Decimal:
        # A New API response is settled from /api/log/token.  If that log is
        # temporarily unavailable, never silently charge the configured local
        # model price; the pending marker is retried by the caller/relay.
        if self.new_api_billing_pending or self.new_api_billing_source == "new_api":
            return Decimal(0)
        if not self.is_official_usage:
            return Decimal(0)
        if self._request_unit_price > Decimal("1e-6"):
            return self.request_price
        return self.prompt_price + self.completion_price

    @property
    def total_price(self) -> Decimal:
        if self.is_error:
            return Decimal(0)
        # New API's consume log is the only authoritative bill. A provider
        # response may carry a provisional price while that log is pending;
        # never charge or expose it as a settled amount.
        if self.new_api_billing_pending:
            return Decimal(0)
        _, upstream_price = self.upstream_price
        if upstream_price is not None:
            # A provider/New API cost is authoritative even when the response
            # has no completion text (for example a tool-only turn).  The
            # empty-response policy only applies when there is no upstream
            # accounting value to preserve.
            return upstream_price
        # A response tagged as New API has no trustworthy local price when the
        # consume log omitted quota/cost.  In particular, do not apply the
        # configurable minimum charge: that would turn a missing receipt into
        # a bill and violate the provider-authoritative settlement contract.
        if self.new_api_billing_source == "new_api":
            return Decimal(0)
        if self.is_empty_response and self.empty_no_cost:
            return Decimal(0)
        if not self.is_official_usage:
            return Decimal(0)
        return max(
            self.locally_calculated_price,
            Decimal(USAGE_CALCULATE_MINIMUM_COST.value),
        )

    @property
    def new_api_billing_pending(self) -> bool:
        usage = self.usage.model_dump(exclude_unset=True, exclude_none=True)
        return bool(usage.get(NEW_API_BILLING_PENDING))

    @property
    def new_api_billing_source(self) -> Optional[str]:
        usage = self.usage.model_dump(exclude_unset=True, exclude_none=True)
        value = usage.get("new_api_billing_source")
        return str(value) if value not in {None, ""} else None

    def add_usage_to_resp(self, response: dict) -> dict:
        if not isinstance(response, dict):
            return response
        response["usage"] = self.usage_with_cost
        return response

    @property
    def usage_with_cost(self) -> dict:
        upstream_key, upstream_price = self.upstream_price
        usage = self.usage.model_dump(exclude_unset=True, exclude_none=True)
        upstream_detail = usage.get("cost_detail")
        cost_detail = (
            dict(upstream_detail)
            if isinstance(upstream_detail, dict)
            else {
                "request_price": float(self.request_price),
                "prompt_price": float(self.prompt_price),
                "completion_price": float(self.completion_price),
            }
        )
        usage_source = usage.get("new_api_billing_source")
        if usage_source == "new_api":
            price_source = "new_api"
        elif upstream_price is not None:
            price_source = "upstream"
        else:
            price_source = "local"
        cost_detail.update(
            {
                "price_source": price_source,
                "upstream_price_key": upstream_key,
                "is_calculate": False,
                "is_official_usage": self.is_official_usage,
                "is_error": self.is_error,
                "is_empty_response": self.is_empty_response,
                "empty_no_cost": self.empty_no_cost,
                "new_api_billing_pending": self.new_api_billing_pending,
            }
        )
        total_price = float(self.total_price)
        return {
            **usage,
            "total_cost": total_price,
            "total_price": total_price,
            "cost_detail": cost_detail,
        }

    @property
    def usage_message(self) -> str:
        return "data: %s\n\n" % json.dumps(
            {
                "id": self.remote_id,
                "created": int(time.time()),
                "model": self.model_id,
                "choices": [],
                "object": (
                    "chat.completion.chunk" if self.is_stream else "chat.completion"
                ),
                "usage": self.usage_with_cost,
            }
        )

    def run(self, response: Union[dict, bytes, str]) -> None:
        try:
            self._run(response)
        except Exception as e:
            logger.warning("[credit_deduct_failed] unknown error %s", e)

    def _run(self, response: Union[dict, bytes, str]) -> None:
        if not isinstance(response, (dict, bytes, str)):
            logger.warning("[credit_deduct] response is type of %s", type(response))
            return

        # prompt messages
        messages = self.body.get("messages", [])
        if not messages:
            raise HTTPException(status_code=400, detail="prompt messages is empty")

        # stream
        if self.is_stream:
            _response = self.clean_response(
                response=response,
                default_response={
                    "choices": [{"delta": {"content": self.to_str(response)}}],
                },
            )
            if not _response:
                return
            # validate
            response = ChatCompletionChunk.model_validate(_response)

        # non-stream
        else:
            _response = self.clean_response(
                response=response,
                default_response={
                    "choices": [{"message": {"content": self.to_str(response)}}],
                },
            )
            if not _response:
                return
            # validate
            response = ChatCompletion.model_validate(_response)

        # check for error
        if _response.get("error"):
            self.is_error = True
            return

        # record is
        self.remote_id = getattr(response, "id", "")

        # calculate
        is_official_usage, usage = calculator.calculate_usage(
            cached_usage=self.usage,
            model_id=self.model_id,
            messages=messages,
            response=response,
        )

        # use official usage
        if is_official_usage:
            self.is_official_usage = True
            self.usage = usage
            return
        if self.is_official_usage:
            return

        # Missing provider usage is intentionally not estimated locally.
        return

    def clean_response(
        self, response: Union[dict, bytes, str], default_response: dict
    ) -> dict:
        # dict
        if isinstance(response, dict):
            return response
        # str or bytes
        if isinstance(response, bytes):
            _response = response.decode("utf-8")
        else:
            _response = response
        # remove prefix
        _response = _response.strip().lstrip("data: ")
        if _response.startswith("[DONE]") or not _response:
            return {}
        try:
            _response = json.loads(_response)
        except json.decoder.JSONDecodeError:
            _response = default_response
        return _response

    def to_str(self, data: any) -> str:
        if isinstance(data, str):
            return data.strip()
        if isinstance(data, bytes):
            return data.decode("utf-8").strip()
        return str(data)
