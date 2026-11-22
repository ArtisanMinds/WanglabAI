from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from open_webui.utils.credit import utils


@pytest.mark.parametrize(
    "balance,admitted",
    [
        ("-1", False),
        ("0", False),
        ("0.000999999", False),
        ("0.001", False),
        ("0.001000001", True),
        ("1", True),
        ("NaN", False),
        ("Infinity", False),
        ("invalid", False),
        (None, False),
    ],
)
def test_provider_admission_requires_balance_above_one_thousandth(
    monkeypatch, balance, admitted
):
    wallet = SimpleNamespace(credit=balance) if balance is not None else None
    monkeypatch.setattr(utils.Credits, "get_credit_by_user_id", Mock(return_value=wallet))
    if admitted:
        utils.ensure_sufficient_credit("user-a")
    else:
        with pytest.raises(HTTPException) as refused:
            utils.ensure_sufficient_credit("user-a")
        assert refused.value.status_code == 403


@pytest.mark.parametrize(
    "locale,message",
    [("zh-CN", utils.DEFAULT_NO_CREDIT_MESSAGE_ZH), ("en-US", utils.DEFAULT_NO_CREDIT_MESSAGE_EN)],
)
def test_insufficient_balance_preserves_localized_message_error(monkeypatch, locale, message):
    monkeypatch.setattr(
        utils.Credits, "get_credit_by_user_id", Mock(return_value=SimpleNamespace(credit="0.001"))
    )
    update = Mock()
    monkeypatch.setattr(utils.Chats, "upsert_message_to_chat_by_id_and_message_id", update)
    request = Request({"type": "http", "headers": [(b"accept-language", locale.encode())]})
    with pytest.raises(HTTPException) as refused:
        utils.ensure_sufficient_credit(
            "user-a", request=request, metadata={"chat_id": "chat-a", "message_id": "message-a"}
        )
    assert refused.value.detail == message
    update.assert_called_once_with("chat-a", "message-a", {"error": {"content": message}})


def test_group_credit_refusal_addresses_member_without_disclosing_pi_balance(monkeypatch):
    from open_webui.utils.library import funding

    monkeypatch.setattr(funding, "chat_payer", lambda chat, member: "pi")
    wallet = Mock(return_value=SimpleNamespace(credit=0))
    monkeypatch.setattr(utils.Credits, "get_credit_by_user_id", wallet)
    with pytest.raises(HTTPException) as error:
        utils.ensure_sufficient_credit("member", metadata={"chat_id": "shared"})
    wallet.assert_called_once_with(user_id="pi")
    assert error.value.detail == "课题组任务暂时无法开始，请联系 PI。"
