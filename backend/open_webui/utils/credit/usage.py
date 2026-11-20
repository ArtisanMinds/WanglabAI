import json
import logging
import time
from decimal import Decimal
from typing import Any, List, Optional, Union, Tuple

import tiktoken
from fastapi import HTTPException
from tiktoken import Encoding

from open_webui.env import GLOBAL_LOG_LEVEL
from open_webui.models.credits import AddCreditForm, Credits, SetCreditFormDetail
from open_webui.models.models import Models
from open_webui.models.users import UserModel
from open_webui.utils.credit.models import (
    CompletionUsage,
    ChatCompletion,
    ChatCompletionChunk,
)
from open_webui.utils.new_api_billing import (
    NEW_API_BILLING_PENDING,
    new_api_billed_cost,
)
from open_webui.utils.response import USAGE_COST_KEYS

logger = logging.getLogger(__name__)
logger.setLevel(GLOBAL_LOG_LEVEL)


class ApproximateEncoding:
    """Reversible offline tokenizer used only for context sizing."""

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
        self.remote_id = ""
        self.user = user
        self.model_id = model_id
        self.model = Models.get_model_by_id(self.model_id)
        self.body = body
        self.is_stream = is_stream
        self.idempotency_key = idempotency_key
        self.usage = CompletionUsage(prompt_tokens=0, completion_tokens=0)
        self.is_official_usage = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        # A stopped or failed response can still have an authoritative charge.
        price_key, price = self.authoritative_price
        if price is None:
            logger.info(
                "[credit_deduct] authoritative New API billing unavailable; deferring settlement: %s",
                self.idempotency_key,
            )
            return
        library_prefix = f"library:{self.user.id}:"
        request_suffix = f":{self.new_api_request_id}"
        key = self.idempotency_key or ""
        library_job_id = key[len(library_prefix):-len(request_suffix)] if (
            key.startswith(library_prefix) and key.endswith(request_suffix)
        ) else ""
        _credit, created = Credits.add_credit_by_user_id_once(
            form_data=AddCreditForm(
                user_id=self.user.id,
                amount=-price,
                idempotency_key=self.idempotency_key,
                detail=SetCreditFormDetail(
                    usage={
                        **self.usage_with_cost,
                        "price_source": "new_api",
                        "upstream_price_key": price_key,
                    },
                    api_params={
                        "model": (
                            self.model.model_dump(exclude_unset=True, exclude_none=True)
                            if self.model
                            else {"id": self.model_id}
                        ),
                        "is_stream": self.is_stream,
                        **({"library_job_id": library_job_id} if library_job_id else {}),
                    },
                    desc=f"updated by {self.__class__.__name__}",
                ),
            )
        )
        if not created:
            original = Credits.get_settled_new_api_cost(
                self.user.id, self.new_api_request_id, self.idempotency_key,
            )
            if original:
                usage = self.usage.model_dump(exclude_unset=True, exclude_none=True)
                usage.pop("new_api_billing_multiplier", None)
                self.usage = CompletionUsage.model_validate({**usage, **original})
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
            price,
        )

    @property
    def is_empty_response(self) -> bool:
        return self.usage.completion_tokens <= 0

    @property
    def authoritative_price(self) -> tuple[Optional[str], Optional[Decimal]]:
        usage = self.usage.model_dump(exclude_unset=True, exclude_none=True)
        if (
            self.new_api_billing_pending
            or self.new_api_billing_source != "new_api"
            or not self.new_api_request_id
        ):
            return None, None
        price = new_api_billed_cost(usage)
        return ("new_api_quota", price) if price is not None else (None, None)

    @property
    def total_price(self) -> Decimal:
        return self.authoritative_price[1] or Decimal(0)

    @property
    def new_api_billing_pending(self) -> bool:
        usage = self.usage.model_dump(exclude_unset=True, exclude_none=True)
        return bool(usage.get(NEW_API_BILLING_PENDING))

    @property
    def new_api_billing_source(self) -> Optional[str]:
        usage = self.usage.model_dump(exclude_unset=True, exclude_none=True)
        value = usage.get("new_api_billing_source")
        return str(value) if value not in {None, ""} else None

    @property
    def new_api_request_id(self) -> Optional[str]:
        usage = self.usage.model_dump(exclude_unset=True, exclude_none=True)
        value = usage.get("new_api_request_id")
        return str(value).strip() if value not in {None, ""} else None

    def add_usage_to_resp(self, response: dict) -> dict:
        if not isinstance(response, dict):
            return response
        response["usage"] = self.usage_with_cost
        return response

    @property
    def usage_with_cost(self) -> dict:
        usage = self.usage.model_dump(exclude_unset=True, exclude_none=True)
        price_key, price = self.authoritative_price
        if price is None:
            for key in USAGE_COST_KEYS:
                usage.pop(key, None)
            usage.pop("cost_detail", None)
            return usage
        detail = usage.get("cost_detail")
        cost_detail = dict(detail) if isinstance(detail, dict) else {}
        cost_detail.update(
            {
                "price_source": "new_api",
                "upstream_price_key": price_key,
                "new_api_billing_pending": False,
            }
        )
        usage["total_cost"] = float(price)
        usage["total_price"] = float(price)
        usage["cost_detail"] = cost_detail
        return usage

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
