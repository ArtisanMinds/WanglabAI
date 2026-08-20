from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing import List, Union, Optional

from open_webui.utils.response import normalize_usage


class CompletionTokensDetails(BaseModel):
    model_config = ConfigDict(extra="allow")
    reasoning_tokens: Optional[int] = None


class PromptTokensDetails(BaseModel):
    model_config = ConfigDict(extra="allow")
    cached_tokens: Optional[int] = None
    cached_tokens_write: Optional[int] = None


class CompletionUsage(BaseModel):
    model_config = ConfigDict(extra="allow")
    # Providers are allowed to omit any bucket, including total_tokens.  In
    # particular, DSH/New API may expose disjoint usage buckets without a
    # provider-computed total.  Never make validation invent that field.
    total_tokens: Optional[int] = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    uncached_input_tokens: Optional[int] = None
    cache_read_tokens: Optional[int] = None
    cache_write_tokens: Optional[int] = None
    reasoning_tokens: Optional[int] = None
    prompt_tokens_details: Optional[PromptTokensDetails] = None
    completion_tokens_details: Optional[CompletionTokensDetails] = None
    input_tokens_details: Optional[PromptTokensDetails] = None
    output_tokens_details: Optional[CompletionTokensDetails] = None

    @model_validator(mode="before")
    @classmethod
    def format_input(cls, data: dict) -> dict:
        if not isinstance(data, dict):
            return data
        normalized = normalize_usage(dict(data))
        if not normalized:
            return data
        return {**data, **normalized}


class ChatCompletionMessage(BaseModel):
    model_config = ConfigDict(extra="allow")
    content: Optional[str] = None


class ChoiceDelta(BaseModel):
    model_config = ConfigDict(extra="allow")
    content: Optional[str] = None


class Choice(BaseModel):
    model_config = ConfigDict(extra="allow")
    message: Optional[ChatCompletionMessage] = Field(
        default_factory=lambda: ChatCompletionMessage()
    )
    delta: Optional[ChoiceDelta] = Field(default_factory=lambda: ChoiceDelta())


class ChatCompletion(BaseModel):
    model_config = ConfigDict(extra="allow")
    choices: List[Choice] = Field(default_factory=lambda: [])
    usage: Optional[CompletionUsage] = None


class ChatCompletionChunk(BaseModel):
    model_config = ConfigDict(extra="allow")
    choices: List[Choice] = Field(default_factory=lambda: [])
    usage: Optional[CompletionUsage] = None


class FileFile(BaseModel):
    model_config = ConfigDict(extra="allow")

    file_data: Optional[str] = Field(default="")
    file_id: Optional[str] = Field(default="")
    filename: Optional[str] = Field(default="")


class InputAudio(BaseModel):
    model_config = ConfigDict(extra="allow")

    data: Optional[str] = Field(default="")
    format: Optional[str] = Field(default="")


class ImageURL(BaseModel):
    model_config = ConfigDict(extra="allow")

    url: Optional[str] = Field(default="")
    detail: Optional[str] = Field(default="")


class MessageContent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Optional[str] = Field(default="")
    text: Optional[str] = Field(default="")
    image_url: Optional[ImageURL] = Field(default_factory=lambda: ImageURL())
    input_audio: Optional[InputAudio] = Field(default_factory=lambda: InputAudio())
    file: Optional[FileFile] = Field(default_factory=lambda: FileFile())


class MessageItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    role: str
    content: Union[str, list[MessageContent]] = Field(default="")
