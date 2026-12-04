import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import jwt
import pytest
from authlib.jose import JsonWebKey
from authlib.jose.errors import JoseError
from fastapi import FastAPI, Request, Response

from open_webui.routers import auths
from open_webui.utils import oauth


def _login_client(monkeypatch, **kwargs):
    monkeypatch.setattr(oauth, "OAUTH_PROVIDERS", {
        "provider": {"register": lambda registry: registry.register("provider", **kwargs)},
    })
    manager = oauth.OAuthManager(SimpleNamespace(state=SimpleNamespace(redis=None)))
    return manager.get_client("provider")


@pytest.mark.asyncio
@pytest.mark.parametrize("algorithm", ["HS256", "HS384", "HS512", "RS256"])
@pytest.mark.parametrize("kid", [None, "provider-key"])
async def test_login_verifies_id_tokens_with_the_correct_key(monkeypatch, algorithm, kid):
    secret = "client-secret-with-enough-entropy-for-hmac-signatures" * 2
    options = {"kid": kid} if kid else {}
    if algorithm.startswith("HS"):
        signing_key = secret
        # HMAC uses the client secret even though the provider publishes RSA.
        published = JsonWebKey.generate_key("RSA", 2048, is_private=True).as_dict()
    else:
        key = JsonWebKey.generate_key("RSA", 2048, is_private=True, options=options)
        signing_key, published = key.as_pem(is_private=True), key.as_dict()
    client = _login_client(
        monkeypatch, client_id="client", client_secret=secret,
        issuer="https://provider.test", jwks={"keys": [published]},
        id_token_signing_alg_values_supported=[algorithm],
    )
    claims = {
        "iss": "https://provider.test", "sub": "person", "aud": "client",
        "iat": int(time.time()), "exp": int(time.time()) + 300, "nonce": "nonce",
    }
    encoded = jwt.encode(claims, signing_key, algorithm=algorithm, headers=options)
    assert (await client.parse_id_token({"id_token": encoded}, "nonce"))["sub"] == "person"
    assert client.server_metadata["jwks"] == {"keys": [published]}


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["secret", "nonce", "audience", "issuer", "expired", "algorithm"])
async def test_hmac_login_keeps_signature_and_claim_validation(monkeypatch, invalid):
    secret = "configured-client-secret" * 3
    client = _login_client(
        monkeypatch, client_id="client", client_secret=secret,
        issuer="https://provider.test", jwks={"keys": []},
        id_token_signing_alg_values_supported=["HS256"],
    )
    claims = {
        "iss": "https://provider.test", "sub": "person", "aud": "client",
        "iat": int(time.time()), "exp": int(time.time()) + 300, "nonce": "nonce",
    }
    if invalid == "audience":
        claims["aud"] = "another-client"
    elif invalid == "issuer":
        claims["iss"] = "https://another.test"
    elif invalid == "expired":
        claims["exp"] = int(time.time()) - 300
    encoded = jwt.encode(
        claims, "wrong-secret" * 6 if invalid == "secret" else secret,
        algorithm="HS384" if invalid == "algorithm" else "HS256",
    )
    with pytest.raises(JoseError):
        await client.parse_id_token({"id_token": encoded}, "wrong-nonce" if invalid == "nonce" else "nonce")


@pytest.mark.asyncio
async def test_callback_retains_recently_refreshed_sessions_when_at_limit(monkeypatch):
    monkeypatch.setattr(oauth, "OAUTH_PROVIDERS", {"provider": {}})
    monkeypatch.setattr(oauth, "OAUTH_MAX_SESSIONS_PER_USER", 2)
    for flag in ("OAUTH_UPDATE_NAME_ON_LOGIN", "OAUTH_UPDATE_EMAIL_ON_LOGIN", "OAUTH_UPDATE_PICTURE_ON_LOGIN", "ENABLE_OAUTH_GROUP_MANAGEMENT"):
        monkeypatch.setattr(oauth.auth_manager_config, flag, False)
    monkeypatch.setattr(oauth.auth_manager_config, "OAUTH_ALLOWED_DOMAINS", ["*"])
    user = SimpleNamespace(id="owner", role="user", email="person@example.test")
    monkeypatch.setattr(oauth.Users, "get_user_by_oauth_sub", Mock(return_value=user))
    manager = object.__new__(oauth.OAuthManager)
    manager.get_user_role = Mock(return_value="user")
    client = SimpleNamespace(authorize_access_token=AsyncMock(return_value={
        "access_token": "access", "expires_in": 3600,
        "userinfo": {"sub": "person", "email": user.email, "name": "Person"},
    }))
    manager.get_client = Mock(return_value=client)
    monkeypatch.setattr(oauth, "create_token", Mock(return_value="jwt"))
    sessions = [
        SimpleNamespace(id="old-active", provider="provider", created_at=1, updated_at=30),
        SimpleNamespace(id="new-inactive", provider="provider", created_at=20, updated_at=20),
        SimpleNamespace(id="other-provider", provider="another", created_at=1, updated_at=1),
    ]
    monkeypatch.setattr(oauth.OAuthSessions, "get_sessions_by_user_id", Mock(return_value=sessions))
    delete = Mock()
    monkeypatch.setattr(oauth.OAuthSessions, "delete_session_by_id", delete)
    monkeypatch.setattr(oauth.OAuthSessions, "create_session", Mock(return_value=SimpleNamespace(id="new-session")))
    app = FastAPI()
    app.state.config = SimpleNamespace(WEBUI_URL="https://webui.test")
    request = Request({"type": "http", "app": app, "headers": [], "scheme": "https", "server": ("webui.test", 443), "path": "/callback"})

    response = await manager.handle_callback(request, "provider", Response(), db="test-db")

    assert response.status_code == 307
    assert response.headers["location"] == "https://webui.test/auth"
    delete.assert_called_once_with("new-inactive", db="test-db")
    assert any("oauth_session_id=new-session" in cookie for cookie in response.headers.getlist("set-cookie"))


@pytest.mark.asyncio
@pytest.mark.parametrize("owner,token_owner,other_provider,deleted", [
    ("owner", "owner", "provider", True),
    ("owner", "owner", "another", False),
    ("owner", "foreign", "provider", False),
    ("owner", None, "provider", False),
])
async def test_signout_removes_only_owned_redundant_provider_session(monkeypatch, owner, token_owner, other_provider, deleted):
    session = SimpleNamespace(id="browser", user_id=owner, provider="provider", token={})
    monkeypatch.setattr(auths.OAuthSessions, "get_session_by_id", Mock(return_value=session))
    monkeypatch.setattr(auths.OAuthSessions, "get_sessions_by_user_id", Mock(return_value=[
        session, SimpleNamespace(id="other", provider=other_provider),
    ]))
    delete = Mock()
    monkeypatch.setattr(auths.OAuthSessions, "delete_session_by_id", delete)
    monkeypatch.setattr(auths, "decode_token", Mock(return_value={"id": token_owner} if token_owner else None))
    monkeypatch.setattr(auths, "invalidate_token", AsyncMock())
    monkeypatch.setattr(auths.OPENID_END_SESSION_ENDPOINT, "value", "https://provider.test/logout")
    app = FastAPI()
    request = Request({"type": "http", "app": app, "method": "GET", "path": "/signout", "headers": [
        (b"cookie", b"token=jwt; oauth_session_id=browser"),
    ]})

    response = await auths.signout(request, Response(), db="test-db")

    assert response.status_code == 200
    if deleted:
        delete.assert_called_once_with("browser", db="test-db")
    else:
        delete.assert_not_called()
    assert any("oauth_session_id=" in cookie and "Max-Age=0" in cookie for cookie in response.headers.getlist("set-cookie"))


@pytest.mark.asyncio
@pytest.mark.parametrize("existing,expected_writes", [("Asia/Shanghai", 0), ("UTC", 1)])
async def test_timezone_update_only_saves_changes(monkeypatch, existing, expected_writes):
    update = Mock()
    monkeypatch.setattr(auths.Users, "update_user_by_id", update)
    result = await auths.update_timezone(
        auths.UpdateTimezoneForm(timezone="Asia/Shanghai"),
        SimpleNamespace(id="owner", timezone=existing), db="test-db",
    )
    assert result == {"status": True}
    assert update.call_count == expected_writes
