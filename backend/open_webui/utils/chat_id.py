from typing import Optional


CHANNEL_CHAT_ID_PREFIX = "channel:"


def is_saved_chat_id(chat_id: Optional[str]) -> bool:
    return bool(chat_id) and not chat_id.startswith(CHANNEL_CHAT_ID_PREFIX)
