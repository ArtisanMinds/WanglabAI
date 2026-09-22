import json
import re
from datetime import datetime
from typing import Any, Optional


DEFAULT_TITLE_GENERATION_PROMPT_TEMPLATE = """Generate a concise 3-5 word title for this conversation.
Reply with one JSON object only: {\"title\": \"...\"}
Conversation:
{{MESSAGES:END:4}}"""


def title_generation_template(
    template: str, messages: list[dict] | None, user: Optional[Any] = None
) -> str:
    """Expand the standard OpenWebUI title prompt variables."""
    rendered = prompt_template(template, user)
    source = messages or []
    rendered = re.sub(
        r"\{\{MESSAGES:END:(\d+)\}\}",
        lambda match: json.dumps(source[-int(match.group(1)) :], ensure_ascii=False),
        rendered,
        flags=re.I,
    )
    rendered = rendered.replace("{{MESSAGES}}", json.dumps(source, ensure_ascii=False))
    return rendered


def parse_generated_title(value: object) -> str | None:
    """Extract only a structured model title; never use prompt text as a title.

    OpenWebUI asks the task model for ``{"title": "..."}``.  Providers may
    wrap that object in a markdown fence or a short preamble, but a bare
    sentence is not a valid title response: accepting it makes a failed task
    silently copy arbitrary model/user text into the sidebar.  Responses API
    callers can pass an already-decoded ``{"title": ...}`` object, so that
    shape is accepted directly as well.
    """
    if isinstance(value, dict):
        value = value.get("title")
        if not isinstance(value, str):
            return None
        return _normalize_generated_title(value)
    if not isinstance(value, str):
        return None

    # A gateway may retain a reasoning preamble containing an example JSON
    # object. Only parse the final answer, not a title suggested while thinking.
    text = re.sub(
        r"<(think|analysis|reasoning)\b[^>]*>.*?</\1\s*>",
        "",
        value,
        flags=re.IGNORECASE | re.DOTALL,
    ).strip()
    if re.search(r"<(?:think|analysis|reasoning)\b", text, re.IGNORECASE):
        text = re.split(r"<(?:think|analysis|reasoning)\b", text, flags=re.IGNORECASE)[0].strip()
    if text.startswith("```"):
        text = re.sub(
            r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL
        ).strip()
    decoder = json.JSONDecoder()
    title = None
    offset = 0
    while (start := text.find("{", offset)) >= 0:
        try:
            parsed, length = decoder.raw_decode(text[start:])
        except (TypeError, ValueError):
            offset = start + 1
            continue
        offset = start + length
        if isinstance(parsed, dict) and "title" in parsed:
            # Keep the final structured answer when the model precedes it
            # with an example. Never concatenate unrelated JSON objects.
            title = _normalize_generated_title(parsed.get("title"))
    return title


def _normalize_generated_title(value: object) -> str | None:
    """Normalize one decoded title and reject numeric placeholder output."""
    if not isinstance(value, str):
        return None
    title = re.sub(r"\s+", " ", value).strip()
    if (
        not title
        or re.fullmatch(r"[\d\s._-]+", title)
        or title.casefold() in {"new chat", "new conversation", "新对话", "未命名对话"}
    ):
        return None
    return title[:160]


def prompt_variables_template(template: str, variables: dict[str, str]) -> str:
    for variable, value in variables.items():
        template = template.replace(variable, value)
    return template


def prompt_template(template: str, user: Optional[Any] = None) -> str:
    user_variables = {}
    if user:
        if hasattr(user, "model_dump"):
            user = user.model_dump()
        if isinstance(user, dict):
            user_info = user.get("info", {}) or {}
            birth_date = user.get("date_of_birth")
            age = None
            if birth_date:
                try:
                    if isinstance(birth_date, str):
                        birth_date = datetime.strptime(birth_date, "%Y-%m-%d")
                    today = datetime.now()
                    age = (
                        today.year
                        - birth_date.year
                        - (
                            (today.month, today.day)
                            < (birth_date.month, birth_date.day)
                        )
                    )
                except (TypeError, ValueError):
                    pass
            user_variables = {
                "name": str(user.get("name")),
                "email": str(user.get("email")),
                "location": str(user_info.get("location")),
                "bio": str(user.get("bio")),
                "gender": str(user.get("gender")),
                "birth_date": str(birth_date),
                "age": str(age),
            }

    current = datetime.now()
    formatted_date = current.strftime("%Y-%m-%d")
    formatted_time = current.strftime("%I:%M:%S %p")
    replacements = {
        "{{CURRENT_DATE}}": formatted_date,
        "{{CURRENT_TIME}}": formatted_time,
        "{{CURRENT_DATETIME}}": f"{formatted_date} {formatted_time}",
        "{{CURRENT_WEEKDAY}}": current.strftime("%A"),
        "{{USER_NAME}}": user_variables.get("name", "Unknown"),
        "{{USER_EMAIL}}": user_variables.get("email", "Unknown"),
        "{{USER_BIO}}": user_variables.get("bio", "Unknown"),
        "{{USER_GENDER}}": user_variables.get("gender", "Unknown"),
        "{{USER_BIRTH_DATE}}": user_variables.get("birth_date", "Unknown"),
        "{{USER_AGE}}": user_variables.get("age", "Unknown"),
        "{{USER_LOCATION}}": user_variables.get("location", "Unknown"),
    }
    for variable, value in replacements.items():
        template = template.replace(variable, str(value))
    return template
