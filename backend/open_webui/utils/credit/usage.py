import json
import logging
import time
from decimal import Decimal
from typing import List, Union, Tuple

import tiktoken
from fastapi import HTTPException
from tiktoken import Encoding

from open_webui.config import (
    CREDIT_NO_CHARGE_EMPTY_RESPONSE,
    USAGE_CALCULATE_MODEL_PREFIX_TO_REMOVE,
    USAGE_DEFAULT_ENCODING_MODEL,
    USAGE_CALCULATE_MINIMUM_COST,
)
from open_webui.env import GLOBAL_LOG_LEVEL
from open_webui.models.credits import AddCreditForm, Credits, SetCreditFormDetail
from open_webui.models.models import Models
from open_webui.models.users import UserModel
from open_webui.utils.credit.models import (
    MessageContent,
    CompletionUsage,
    ChatCompletion,
    ChatCompletionChunk,
    MessageItem,
)
from open_webui.utils.credit.utils import (
    get_model_price,
    calculate_image_token,
)

logger = logging.getLogger(__name__)
logger.setLevel(GLOBAL_LOG_LEVEL)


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
            # use provider usage
            if response.usage is not None:
                return True, response.usage

            # init
            usage = CompletionUsage(
                prompt_tokens=0, completion_tokens=0, total_tokens=0
            )
            encoder = self.get_encoder(
                model_id=model_id,
                model_prefix_to_remove=model_prefix_to_remove,
                default_model_for_encoding=default_model_for_encoding,
            )

            # prompt tokens
            # only calculate once
            if cached_usage.prompt_tokens:
                usage.prompt_tokens = cached_usage.prompt_tokens
            else:
                for message in [
                    MessageItem.model_validate(message) for message in messages
                ]:
                    if isinstance(message.content, str):
                        usage.prompt_tokens += len(
                            encoder.encode(message.content or "")
                        )
                    if isinstance(message.content, list):
                        for item in message.content:
                            item: MessageContent
                            if item.type == "text":
                                usage.prompt_tokens += len(
                                    encoder.encode(item.text or "")
                                )
                            elif item.type == "image_url":
                                usage.prompt_tokens += calculate_image_token(
                                    model_id, item.image_url
                                )

            # completion tokens
            choices = response.choices
            if choices:
                choice = choices[0]
                if isinstance(response, ChatCompletion):
                    content = choice.message.content or ""
                    usage.completion_tokens = len(
                        # strip <think> to avoid empty token calculation
                        encoder.encode(content.lstrip("<think>"))
                    )
                elif isinstance(response, ChatCompletionChunk):
                    content = choice.delta.content or ""
                    # strip <think> to avoid empty token calculation
                    usage.completion_tokens = len(
                        encoder.encode(content.lstrip("<think>"))
                    )

            # total tokens
            usage.total_tokens = usage.prompt_tokens + usage.completion_tokens
            return False, usage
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
    ) -> None:
        self.is_error = False
        self.empty_no_cost = CREDIT_NO_CHARGE_EMPTY_RESPONSE.value
        self.remote_id = ""
        self.user = user
        self.model_id = model_id
        self.model = Models.get_model_by_id(self.model_id)
        self.body = body
        self.is_stream = is_stream
        self.usage = CompletionUsage(
            prompt_tokens=0, completion_tokens=0, total_tokens=0
        )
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
        Credits.add_credit_by_user_id(
            form_data=AddCreditForm(
                user_id=self.user.id,
                amount=Decimal(-self.total_price),
                detail=SetCreditFormDetail(
                    usage={
                        "total_price": float(self.total_price),
                        "prompt_unit_price": float(self.prompt_unit_price),
                        "completion_unit_price": float(self.completion_unit_price),
                        "request_unit_price": float(self._request_unit_price),
                        "is_calculate": not self.is_official_usage,
                        "is_empty_response": self.is_empty_response,
                        "empty_no_cost": self.empty_no_cost,
                        **self.usage.model_dump(exclude_unset=True, exclude_none=True),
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
    def total_price(self) -> Decimal:
        if self.is_error or (self.is_empty_response and self.empty_no_cost):
            return Decimal(0)
        if self._request_unit_price > Decimal("1e-6"):
            # Per-call pricing
            total_price = self.request_price
        else:
            # Token-based pricing
            total_price = self.prompt_price + self.completion_price
        return max(total_price, Decimal(USAGE_CALCULATE_MINIMUM_COST.value))

    def add_usage_to_resp(self, response: dict) -> dict:
        if not isinstance(response, dict):
            return response
        response["usage"] = self.usage_with_cost
        return response

    @property
    def usage_with_cost(self) -> dict:
        return {
            "total_cost": float(self.total_price),
            "cost_detail": {
                "request_price": float(self.request_price),
                "prompt_price": float(self.prompt_price),
                "completion_price": float(self.completion_price),
                "is_calculate": not self.is_official_usage,
                "is_error": self.is_error,
                "is_empty_response": self.is_empty_response,
                "empty_no_cost": self.empty_no_cost,
            },
            **self.usage.model_dump(exclude_unset=True, exclude_none=True),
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
            model_prefix_to_remove=USAGE_CALCULATE_MODEL_PREFIX_TO_REMOVE.value,
            default_model_for_encoding=USAGE_DEFAULT_ENCODING_MODEL.value,
        )

        # use official usage
        if is_official_usage:
            self.is_official_usage = True
            self.usage = usage
            return
        if self.is_official_usage:
            return

        # use calculated usage
        if self.is_stream:
            self.usage.prompt_tokens = usage.prompt_tokens
            self.usage.completion_tokens += usage.completion_tokens
            self.usage.total_tokens = (
                self.usage.prompt_tokens + self.usage.completion_tokens
            )
            return
        self.usage = usage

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
