import asyncio
import copy
import json
import logging
import mimetypes
import os
import sys
import time
import random
from uuid import uuid4

from contextlib import asynccontextmanager
from urllib.parse import urlencode, parse_qs, urlparse
from pydantic import BaseModel
from sqlalchemy import text

import aiohttp
import anyio.to_thread
import requests
from redis import Redis

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Request,
    status,
    applications,
)
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.openapi.docs import get_swagger_ui_html

from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    Response,
    FileResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles

from starlette_compress import CompressMiddleware

from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.datastructures import Headers

from bs4 import BeautifulSoup

from starsessions import (
    SessionMiddleware as StarSessionsMiddleware,
    SessionAutoloadMiddleware,
)
from starsessions.stores.redis import RedisStore

from open_webui.models.credits import Credits
from open_webui.utils import logger
from open_webui.utils.audit import AuditLevel, AuditLoggingMiddleware
from open_webui.utils.chat_id import is_saved_chat_id
from open_webui.utils.credit.utils import is_free_request, check_credit_by_user_id
from open_webui.utils.logger import start_logger
from open_webui.socket.main import (
    MODELS,
    app as socket_app,
    periodic_usage_pool_cleanup,
    periodic_session_pool_cleanup,
    get_event_emitter,
    get_models_in_use,
)
from open_webui.routers import (
    analytics,
    openai,
    tasks,
    auths,
    chats,
    folders,
    configs,
    groups,
    files,
    models,
    users,
    utils,
    scim,
    credit,
    subscriptions,
    agents,
    agent_files,
    dsh_web,
    agent_runtime as agent_runtime_router,
)

from sqlalchemy.orm import Session
from open_webui.internal.db import ScopedSession, engine, get_session

from open_webui.models.models import Models
from open_webui.models.users import Users
from open_webui.models.chats import Chats
from open_webui.models.agents import (
    ACTIVE_RUN_STATUSES,
    AgentRunConflict,
    Agents,
)

from open_webui.config import (
    # OpenAI
    ENABLE_OPENAI_API,
    OPENAI_API_BASE_URLS,
    OPENAI_API_KEYS,
    OPENAI_API_CONFIGS,
    # Model list
    ENABLE_BASE_MODELS_CACHE,
    # Thread pool size for FastAPI/AnyIO
    THREAD_POOL_SIZE,
    # Terminal Server
    TERMINAL_SERVER_CONNECTIONS,
    FILE_IMAGE_COMPRESSION_WIDTH,
    FILE_IMAGE_COMPRESSION_HEIGHT,
    # WebUI
    WEBUI_AUTH,
    WEBUI_NAME,
    WEBUI_BANNERS,
    WEBHOOK_URL,
    ADMIN_EMAIL,
    SHOW_ADMIN_DETAILS,
    JWT_EXPIRES_IN,
    ENABLE_SIGNUP,
    ENABLE_LOGIN_FORM,
    ENABLE_API_KEYS,
    ENABLE_API_KEYS_ENDPOINT_RESTRICTIONS,
    API_KEYS_ALLOWED_ENDPOINTS,
    ENABLE_FOLDERS,
    ENABLE_USER_WEBHOOKS,
    BYPASS_ADMIN_ACCESS_CONTROL,
    USER_PERMISSIONS,
    DEFAULT_USER_ROLE,
    DEFAULT_GROUP_ID,
    PENDING_USER_OVERLAY_CONTENT,
    PENDING_USER_OVERLAY_TITLE,
    DEFAULT_MODELS,
    DEFAULT_PINNED_MODELS,
    MODEL_ORDER_LIST,
    DEFAULT_MODEL_METADATA,
    DEFAULT_MODEL_PARAMS,
    # WebUI (OAuth)
    ENABLE_OAUTH_ROLE_MANAGEMENT,
    OAUTH_ROLES_CLAIM,
    OAUTH_EMAIL_CLAIM,
    OAUTH_PICTURE_CLAIM,
    OAUTH_USERNAME_CLAIM,
    OAUTH_ALLOWED_ROLES,
    OAUTH_ADMIN_ROLES,
    # WebUI (OAuth)
    ENABLE_OAUTH_ROLE_MANAGEMENT,
    ENV,
    CACHE_DIR,
    STATIC_DIR,
    FRONTEND_BUILD_DIR,
    CORS_ALLOW_ORIGIN,
    DEFAULT_LOCALE,
    OAUTH_PROVIDERS,
    WEBUI_URL,
    # Admin
    ENABLE_ADMIN_CHAT_ACCESS,
    ENABLE_ADMIN_ANALYTICS,
    BYPASS_ADMIN_ACCESS_CONTROL,
    ENABLE_ADMIN_EXPORT,
    AppConfig,
    reset_config,
    CREDIT_NO_CHARGE_EMPTY_RESPONSE,
    USAGE_CALCULATE_MODEL_PREFIX_TO_REMOVE,
    USAGE_DEFAULT_ENCODING_MODEL,
    CREDIT_DEFAULT_CREDIT,
    USAGE_CALCULATE_MINIMUM_COST,
)
from open_webui.env import (
    ENABLE_CUSTOM_MODEL_FALLBACK,
    AUDIT_EXCLUDED_PATHS,
    AUDIT_INCLUDED_PATHS,
    AUDIT_LOG_LEVEL,
    CHANGELOG,
    REDIS_URL,
    REDIS_CLUSTER,
    REDIS_KEY_PREFIX,
    REDIS_SENTINEL_HOSTS,
    REDIS_SENTINEL_PORT,
    WEBSOCKET_REDIS_URL,
    GLOBAL_LOG_LEVEL,
    MAX_BODY_LOG_SIZE,
    VERSION,
    DEPLOYMENT_ID,
    INSTANCE_ID,
    WEBUI_BUILD_HASH,
    WEBUI_SECRET_KEY,
    WEBUI_SESSION_COOKIE_SAME_SITE,
    WEBUI_SESSION_COOKIE_SECURE,
    ENABLE_SIGNUP_PASSWORD_CONFIRMATION,
    WEBUI_AUTH_TRUSTED_EMAIL_HEADER,
    WEBUI_AUTH_TRUSTED_NAME_HEADER,
    WEBUI_AUTH_SIGNOUT_REDIRECT_URL,
    # SCIM
    ENABLE_SCIM,
    SCIM_TOKEN,
    ENABLE_COMPRESSION_MIDDLEWARE,
    ENABLE_WEBSOCKET_SUPPORT,
    BYPASS_MODEL_ACCESS_CONTROL,
    RESET_CONFIG_ON_START,
    ENABLE_VERSION_UPDATE_CHECK,
    ENABLE_OTEL,
    EXTERNAL_PWA_MANIFEST_URL,
    AIOHTTP_CLIENT_SESSION_SSL,
    ENABLE_STAR_SESSIONS_MIDDLEWARE,
    BASE_DIR,
    # Admin Account Runtime Creation
    WEBUI_ADMIN_EMAIL,
    WEBUI_ADMIN_PASSWORD,
    WEBUI_ADMIN_NAME,
    ENABLE_EASTER_EGGS,
    LOG_FORMAT,
    ENABLE_AGENT_RUNTIME,
    AGENT_WORKSPACE_QUOTA_BYTES,
    AGENT_USER_CPU_CORES,
    AGENT_USER_MEMORY_BYTES,
)

from open_webui.utils.models import (
    get_all_models,
    get_all_base_models,
    check_model_access,
    get_filtered_models,
)
from open_webui.utils.chat import (
    generate_chat_completion as chat_completion_handler,
)
from open_webui.utils.middleware import (
    build_chat_response_context,
    process_chat_payload,
    process_chat_response,
)
from open_webui.utils.auth import (
    get_http_authorization_cred,
    decode_token,
    get_admin_user,
    get_verified_user,
    create_admin_user,
    create_token,
)
from open_webui.utils.oauth import (
    OAuthManager,
)
from open_webui.utils.security_headers import SecurityHeadersMiddleware
from open_webui.utils.redis import get_redis_connection
from open_webui.utils.agent_runtime import (
    UnsupportedModelProtocol,
    attach_run_metadata,
    cancel_agent_run,
    enqueue_agent_run,
    finish_agent_run,
    load_agent_run_payload,
    prepare_agent_run,
    is_public_api_compat_path,
    should_use_agent_runtime,
)
from open_webui.utils.harness_runtime import (
    close_harness_http_sessions,
    execute_harness_run,
    harness_search_route,
)
from open_webui.utils.agent_terminal import close_agent_terminal_http_sessions
from open_webui.routers.terminals import close_terminal_proxy_sessions
from open_webui.utils.agent_api import agent_api_completion_response
from open_webui.utils.local_agent_dispatch import (
    enqueue_local_agent_run,
    start_local_agent_dispatcher,
    stop_local_agent_dispatcher,
)
from open_webui.utils.legacy_api import is_removed_api_path

from open_webui.tasks import (
    redis_task_command_listener,
    redis_task_heartbeat,
    list_task_ids_by_item_id,
    create_task,
    get_task_metadata,
    stop_task,
    stop_item_tasks,
    list_tasks,
)  # Import from tasks.py

from open_webui.utils.redis import get_sentinels_from_env


from open_webui.constants import ERROR_MESSAGES

logging.basicConfig(stream=sys.stdout, level=GLOBAL_LOG_LEVEL)
log = logging.getLogger(__name__)


class SPAStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        try:
            response = await super().get_response(path, scope)
        except (HTTPException, StarletteHTTPException) as ex:
            if ex.status_code == 404:
                if path.endswith(".js"):
                    # Return 404 for javascript files
                    raise ex
                else:
                    response = await super().get_response("index.html", scope)
            else:
                raise ex

        if response.media_type == "text/html":
            response.headers["Cache-Control"] = "no-cache"
        return response


if LOG_FORMAT != "json":
    print(rf"""
 ██████╗ ██████╗ ███████╗███╗   ██╗    ██╗    ██╗███████╗██████╗ ██╗   ██╗██╗
██╔═══██╗██╔══██╗██╔════╝████╗  ██║    ██║    ██║██╔════╝██╔══██╗██║   ██║██║
██║   ██║██████╔╝█████╗  ██╔██╗ ██║    ██║ █╗ ██║█████╗  ██████╔╝██║   ██║██║
██║   ██║██╔═══╝ ██╔══╝  ██║╚██╗██║    ██║███╗██║██╔══╝  ██╔══██╗██║   ██║██║
╚██████╔╝██║     ███████╗██║ ╚████║    ╚███╔███╔╝███████╗██████╔╝╚██████╔╝██║
 ╚═════╝ ╚═╝     ╚══════╝╚═╝  ╚═══╝     ╚══╝╚══╝ ╚══════╝╚═════╝  ╚═════╝ ╚═╝


v{VERSION} - building the best AI user interface.
{f"Commit: {WEBUI_BUILD_HASH}" if WEBUI_BUILD_HASH != "dev-build" else ""}
https://github.com/open-webui/open-webui
""")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Store reference to main event loop for sync->async calls (e.g., embedding generation)
    # This allows sync functions to schedule work on the main loop without blocking health checks
    app.state.main_loop = asyncio.get_running_loop()

    app.state.instance_id = INSTANCE_ID
    start_logger()

    if RESET_CONFIG_ON_START:
        reset_config()

    # Create admin account from env vars if specified and no users exist
    if WEBUI_ADMIN_EMAIL and WEBUI_ADMIN_PASSWORD:
        if create_admin_user(WEBUI_ADMIN_EMAIL, WEBUI_ADMIN_PASSWORD, WEBUI_ADMIN_NAME):
            # Disable signup since we now have an admin
            app.state.config.ENABLE_SIGNUP = False

    app.state.redis = get_redis_connection(
        # Multi-worker chat tasks need the same Redis coordination used by
        # WebSocket sessions. Deployments historically configured only the
        # WebSocket URL, which left task cancellation process-local.
        redis_url=REDIS_URL or WEBSOCKET_REDIS_URL,
        redis_sentinels=get_sentinels_from_env(
            REDIS_SENTINEL_HOSTS, REDIS_SENTINEL_PORT
        ),
        redis_cluster=REDIS_CLUSTER,
        async_mode=True,
    )

    if app.state.redis is not None:
        app.state.redis_task_command_listener = asyncio.create_task(
            redis_task_command_listener(app)
        )
        app.state.redis_task_heartbeat = asyncio.create_task(
            redis_task_heartbeat(app.state.redis)
        )

    if THREAD_POOL_SIZE and THREAD_POOL_SIZE > 0:
        limiter = anyio.to_thread.current_default_thread_limiter()
        limiter.total_tokens = THREAD_POOL_SIZE

    asyncio.create_task(periodic_usage_pool_cleanup())
    asyncio.create_task(periodic_session_pool_cleanup())

    from open_webui.utils.subscription_balance_worker import (
        periodic_subscription_balance_reconcile,
    )

    asyncio.create_task(periodic_subscription_balance_reconcile())

    if app.state.config.ENABLE_BASE_MODELS_CACHE:
        try:
            await get_all_models(
                Request(
                    # Creating a mock request object to pass to get_all_models
                    {
                        "type": "http",
                        "asgi.version": "3.0",
                        "asgi.spec_version": "2.0",
                        "method": "GET",
                        "path": "/internal",
                        "query_string": b"",
                        "headers": Headers({}).raw,
                        "client": ("127.0.0.1", 12345),
                        "server": ("127.0.0.1", 80),
                        "scheme": "http",
                        "app": app,
                    }
                ),
                None,
            )
        except Exception as e:
            log.warning(f"Failed to pre-fetch models at startup: {e}")

    # The unified candidate image can dispatch new runs directly in this
    # process. PostgreSQL run state remains the recovery source; the local
    # dispatcher removes the avoidable worker/HTTP hop from the hot path.
    app.state.local_agent_dispatcher = await start_local_agent_dispatcher(app)
    # New API writes consume logs asynchronously. Keep reconciliation driven by
    # durable agent_usage rows so a browser disconnect or process restart
    # cannot lose an authoritative settlement.
    app.state.pending_relay_billing_reconcile = asyncio.create_task(
        agents.periodic_pending_relay_billing_reconcile(app)
    )

    yield

    if hasattr(app.state, "redis_task_command_listener"):
        app.state.redis_task_command_listener.cancel()
    if hasattr(app.state, "redis_task_heartbeat"):
        app.state.redis_task_heartbeat.cancel()
    if hasattr(app.state, "pending_relay_billing_reconcile"):
        app.state.pending_relay_billing_reconcile.cancel()
        try:
            await app.state.pending_relay_billing_reconcile
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("Pending New API billing worker stopped with an error")
    await stop_local_agent_dispatcher(app)
    await close_harness_http_sessions()
    await close_terminal_proxy_sessions()
    await close_agent_terminal_http_sessions()
    await agents.close_relay_http_sessions()
    await dsh_web.close_dsh_web_proxy_sessions()


app = FastAPI(
    title="Open WebUI",
    docs_url="/docs" if ENV == "dev" else None,
    openapi_url="/openapi.json" if ENV == "dev" else None,
    redoc_url=None,
    lifespan=lifespan,
)

# For Open WebUI OIDC/OAuth2
oauth_manager = OAuthManager(app)
app.state.oauth_manager = oauth_manager

app.state.instance_id = None
app.state.config = AppConfig(
    redis_url=REDIS_URL or WEBSOCKET_REDIS_URL,
    redis_sentinels=get_sentinels_from_env(REDIS_SENTINEL_HOSTS, REDIS_SENTINEL_PORT),
    redis_cluster=REDIS_CLUSTER,
    redis_key_prefix=REDIS_KEY_PREFIX,
)
app.state.redis = None

app.state.WEBUI_NAME = WEBUI_NAME

########################################
#
# OPENTELEMETRY
#
########################################

if ENABLE_OTEL:
    from open_webui.utils.telemetry.setup import setup as setup_opentelemetry

    setup_opentelemetry(app=app, db_engine=engine)

########################################
#
# OPENAI
#
########################################

app.state.config.ENABLE_OPENAI_API = ENABLE_OPENAI_API
app.state.config.OPENAI_API_BASE_URLS = OPENAI_API_BASE_URLS
app.state.config.OPENAI_API_KEYS = OPENAI_API_KEYS
app.state.config.OPENAI_API_CONFIGS = OPENAI_API_CONFIGS

app.state.OPENAI_MODELS = {}

########################################
#
# TERMINAL SERVER
#
########################################

app.state.config.TERMINAL_SERVER_CONNECTIONS = TERMINAL_SERVER_CONNECTIONS

########################################
#
# SCIM
#
########################################

app.state.ENABLE_SCIM = ENABLE_SCIM
app.state.SCIM_TOKEN = SCIM_TOKEN

########################################
#
# MODELS
#
########################################

app.state.config.ENABLE_BASE_MODELS_CACHE = ENABLE_BASE_MODELS_CACHE
app.state.BASE_MODELS = []

########################################
#
# WEBUI
#
########################################

app.state.config.WEBUI_URL = WEBUI_URL
app.state.config.ENABLE_SIGNUP = ENABLE_SIGNUP
app.state.config.ENABLE_LOGIN_FORM = ENABLE_LOGIN_FORM

app.state.config.ENABLE_API_KEYS = ENABLE_API_KEYS
app.state.config.ENABLE_API_KEYS_ENDPOINT_RESTRICTIONS = (
    ENABLE_API_KEYS_ENDPOINT_RESTRICTIONS
)
app.state.config.API_KEYS_ALLOWED_ENDPOINTS = API_KEYS_ALLOWED_ENDPOINTS

app.state.config.JWT_EXPIRES_IN = JWT_EXPIRES_IN

app.state.config.SHOW_ADMIN_DETAILS = SHOW_ADMIN_DETAILS
app.state.config.ADMIN_EMAIL = ADMIN_EMAIL

app.state.config.DEFAULT_MODELS = DEFAULT_MODELS
app.state.config.DEFAULT_PINNED_MODELS = DEFAULT_PINNED_MODELS
app.state.config.MODEL_ORDER_LIST = MODEL_ORDER_LIST
app.state.config.DEFAULT_MODEL_METADATA = DEFAULT_MODEL_METADATA
app.state.config.DEFAULT_MODEL_PARAMS = DEFAULT_MODEL_PARAMS


app.state.config.DEFAULT_USER_ROLE = DEFAULT_USER_ROLE
app.state.config.DEFAULT_GROUP_ID = DEFAULT_GROUP_ID

app.state.config.PENDING_USER_OVERLAY_CONTENT = PENDING_USER_OVERLAY_CONTENT
app.state.config.PENDING_USER_OVERLAY_TITLE = PENDING_USER_OVERLAY_TITLE

app.state.config.USER_PERMISSIONS = USER_PERMISSIONS
app.state.config.WEBHOOK_URL = WEBHOOK_URL
app.state.config.BANNERS = WEBUI_BANNERS


app.state.config.ENABLE_FOLDERS = ENABLE_FOLDERS
app.state.config.ENABLE_USER_WEBHOOKS = ENABLE_USER_WEBHOOKS


app.state.config.OAUTH_USERNAME_CLAIM = OAUTH_USERNAME_CLAIM
app.state.config.OAUTH_PICTURE_CLAIM = OAUTH_PICTURE_CLAIM
app.state.config.OAUTH_EMAIL_CLAIM = OAUTH_EMAIL_CLAIM

app.state.config.ENABLE_OAUTH_ROLE_MANAGEMENT = ENABLE_OAUTH_ROLE_MANAGEMENT
app.state.config.OAUTH_ROLES_CLAIM = OAUTH_ROLES_CLAIM
app.state.config.OAUTH_ALLOWED_ROLES = OAUTH_ALLOWED_ROLES
app.state.config.OAUTH_ADMIN_ROLES = OAUTH_ADMIN_ROLES


app.state.AUTH_TRUSTED_EMAIL_HEADER = WEBUI_AUTH_TRUSTED_EMAIL_HEADER
app.state.AUTH_TRUSTED_NAME_HEADER = WEBUI_AUTH_TRUSTED_NAME_HEADER
app.state.WEBUI_AUTH_SIGNOUT_REDIRECT_URL = WEBUI_AUTH_SIGNOUT_REDIRECT_URL
app.state.EXTERNAL_PWA_MANIFEST_URL = EXTERNAL_PWA_MANIFEST_URL

app.state.USER_COUNT = None

app.state.config.FILE_IMAGE_COMPRESSION_WIDTH = FILE_IMAGE_COMPRESSION_WIDTH
app.state.config.FILE_IMAGE_COMPRESSION_HEIGHT = FILE_IMAGE_COMPRESSION_HEIGHT

########################################
# Usage
########################################

app.state.config.CREDIT_NO_CHARGE_EMPTY_RESPONSE = CREDIT_NO_CHARGE_EMPTY_RESPONSE
app.state.config.CREDIT_DEFAULT_CREDIT = CREDIT_DEFAULT_CREDIT
app.state.config.USAGE_CALCULATE_MODEL_PREFIX_TO_REMOVE = (
    USAGE_CALCULATE_MODEL_PREFIX_TO_REMOVE
)
app.state.config.USAGE_DEFAULT_ENCODING_MODEL = USAGE_DEFAULT_ENCODING_MODEL
app.state.config.USAGE_CALCULATE_MINIMUM_COST = USAGE_CALCULATE_MINIMUM_COST

########################################
#
# WEBUI
#
########################################

app.state.MODELS = MODELS

# Add the middleware to the app
if ENABLE_COMPRESSION_MIDDLEWARE:
    app.add_middleware(CompressMiddleware)


class RedirectMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # Check if the request is a GET request
        if request.method == "GET":
            query_params = dict(parse_qs(urlparse(str(request.url)).query))

            redirect_params = {}

            if "shared" in query_params and len(query_params["shared"]) > 0:
                # PWA share_target support

                text = query_params["shared"][0]
                if text:
                    redirect_params["q"] = text

            if redirect_params:
                redirect_url = f"/?{urlencode(redirect_params)}"
                return RedirectResponse(url=redirect_url)

        # Proceed with the normal flow of other requests
        response = await call_next(request)
        return response


app.add_middleware(RedirectMiddleware)
app.add_middleware(SecurityHeadersMiddleware)


@app.middleware("http")
async def reject_removed_capability_apis(request: Request, call_next):
    # Without an explicit tombstone, the final SPA mount turns an unknown GET
    # API path into ``200 text/html``.  Removed OpenWebUI tool/terminal APIs
    # must remain unambiguously unavailable to old clients.
    if is_removed_api_path(request.scope.get("path")):
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": "Not Found"},
        )
    return await call_next(request)


@app.middleware("http")
async def commit_session_after_request(request: Request, call_next):
    response = await call_next(request)
    # log.debug("Commit session after request")
    try:
        ScopedSession.commit()
    finally:
        # CRITICAL: remove() returns the connection to the pool.
        # Without this, connections remain "checked out" and accumulate
        # as "idle in transaction" in PostgreSQL.
        ScopedSession.remove()
    return response


@app.middleware("http")
async def check_url(request: Request, call_next):
    start_time = int(time.time())
    request.state.token = get_http_authorization_cred(
        request.headers.get("Authorization")
    )
    # Fallback to cookie token for browser sessions
    if request.state.token is None and request.cookies.get("token"):
        from fastapi.security import HTTPAuthorizationCredentials

        request.state.token = HTTPAuthorizationCredentials(
            scheme="Bearer", credentials=request.cookies.get("token")
        )

    # Anthropic clients authenticate with x-api-key.  Translate it to the
    # shared request credential for both the public Messages API and the
    # WangH relay paths; the relay still validates its signed run claims
    # after ordinary user authentication succeeds.
    if request.state.token is None and request.headers.get("x-api-key"):
        request_path = request.scope["path"]
        if request_path in {
            "/api/message",
            "/api/v1/messages",
            "/api/v1/responses",
            "/api/v1/wanglab/agents/relay/messages",
            "/api/v1/wanglab/agents/relay/v1/messages",
        } or request_path.startswith("/api/v1/wanglab/agents/relay/runs/"):
            from fastapi.security import HTTPAuthorizationCredentials

            request.state.token = HTTPAuthorizationCredentials(
                scheme="Bearer", credentials=request.headers.get("x-api-key")
            )

    request.state.enable_api_keys = app.state.config.ENABLE_API_KEYS
    response = await call_next(request)
    process_time = int(time.time()) - start_time
    response.headers["X-Process-Time"] = str(process_time)
    return response


@app.middleware("http")
async def inspect_websocket(request: Request, call_next):
    if (
        "/ws/socket.io" in request.scope["path"]
        and request.query_params.get("transport") == "websocket"
    ):
        upgrade = (request.headers.get("Upgrade") or "").lower()
        connection = (request.headers.get("Connection") or "").lower().split(",")
        # Check that there's the correct headers for an upgrade, else reject the connection
        # This is to work around this upstream issue: https://github.com/miguelgrinberg/python-engineio/issues/367
        if upgrade != "websocket" or "upgrade" not in connection:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={"detail": "Invalid WebSocket upgrade request"},
            )
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOW_ORIGIN,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Has-More"],
)

app.mount("/ws", socket_app)

app.include_router(openai.router, prefix="/openai", tags=["openai"])

app.include_router(tasks.router, prefix="/api/v1/tasks", tags=["tasks"])

app.include_router(configs.router, prefix="/api/v1/configs", tags=["configs"])

app.include_router(auths.router, prefix="/api/v1/auths", tags=["auths"])
app.include_router(users.router, prefix="/api/v1/users", tags=["users"])
app.include_router(
    subscriptions.router, prefix="/api/v1/subscriptions", tags=["subscriptions"]
)

app.include_router(credit.router, prefix="/api/v1/credit", tags=["credit"])

app.include_router(chats.router, prefix="/api/v1/chats", tags=["chats"])


app.include_router(models.router, prefix="/api/v1/models", tags=["models"])
app.include_router(folders.router, prefix="/api/v1/folders", tags=["folders"])
app.include_router(groups.router, prefix="/api/v1/groups", tags=["groups"])
app.include_router(files.router, prefix="/api/v1/files", tags=["files"])
if ENABLE_ADMIN_ANALYTICS:
    app.include_router(analytics.router, prefix="/api/v1/analytics", tags=["analytics"])
app.include_router(utils.router, prefix="/api/v1/utils", tags=["utils"])
app.include_router(agents.router, prefix="/api/v1/wanglab/agents", tags=["agents"])
app.include_router(
    dsh_web.router,
    prefix=dsh_web.DSH_WEB_BASE_PATH,
    tags=["wangh-dsh-web"],
    include_in_schema=False,
)
app.include_router(
    agent_files.router,
    prefix="/api/v1/wanglab/agents/workspace",
    tags=["agent-workspace"],
)
app.include_router(
    agent_runtime_router.router,
    prefix="/internal/v1",
    tags=["agent-runtime"],
    include_in_schema=False,
)

# SCIM 2.0 API for identity management
if ENABLE_SCIM:
    app.include_router(scim.router, prefix="/api/v1/scim/v2", tags=["scim"])


try:
    audit_level = AuditLevel(AUDIT_LOG_LEVEL)
except ValueError as e:
    logger.error(f"Invalid audit level: {AUDIT_LOG_LEVEL}. Error: {e}")
    audit_level = AuditLevel.NONE

if audit_level != AuditLevel.NONE:
    app.add_middleware(
        AuditLoggingMiddleware,
        audit_level=audit_level,
        excluded_paths=AUDIT_EXCLUDED_PATHS,
        included_paths=AUDIT_INCLUDED_PATHS,
        max_body_size=MAX_BODY_LOG_SIZE,
    )


##################################
#
# Chat Endpoints
#
##################################


@app.get("/api/models")
@app.get("/api/v1/models")  # Experimental: Compatibility with OpenAI API
async def get_models(
    request: Request, refresh: bool = False, user=Depends(get_verified_user)
):
    def change_preset_model_price(models: list[dict]):
        for model in models:
            base_model_id = model.get("info", {}).get("base_model_id")
            if not base_model_id:
                continue
            base_model = Models.get_model_by_id(model["info"]["base_model_id"])
            if not base_model:
                continue
            model["info"]["price"] = base_model.price
        return models

    all_models = await get_all_models(request, refresh=refresh, user=user)

    models = []
    for model in all_models:
        # Remove profile image URL to reduce payload size
        if model.get("info", {}).get("meta", {}).get("profile_image_url"):
            model["info"]["meta"].pop("profile_image_url", None)

        try:
            model_tags = [
                tag.get("name")
                for tag in model.get("info", {}).get("meta", {}).get("tags", [])
            ]
            tags = [tag.get("name") for tag in model.get("tags", [])]

            tags = list(set(model_tags + tags))
            model["tags"] = [{"name": tag} for tag in tags]
        except Exception as e:
            log.debug(f"Error processing model tags: {e}")
            model["tags"] = []
            pass

        models.append(model)

    model_order_list = request.app.state.config.MODEL_ORDER_LIST
    if model_order_list:
        model_order_dict = {model_id: i for i, model_id in enumerate(model_order_list)}
        # Sort models by order list priority, with fallback for those not in the list
        models.sort(
            key=lambda model: (
                model_order_dict.get(model.get("id", ""), float("inf")),
                (model.get("name", "") or ""),
            )
        )

    models = get_filtered_models(models, user)

    log.debug(
        f"/api/models returned filtered models accessible to the user: {json.dumps([model.get('id') for model in models])}"
    )
    return {"data": change_preset_model_price(models)}


@app.get("/api/models/base")
async def get_base_models(
    request: Request, refresh: bool = False, user=Depends(get_admin_user)
):
    models = await get_all_base_models(request, user=user, refresh=refresh)
    return {"data": models}


async def _process_chat_request(
    request: Request,
    form_data: dict,
    user,
    metadata: dict,
    model: dict,
    model_id: str,
    background_tasks: dict | None,
):
    try:
        form_data, metadata, events = await process_chat_payload(
            request, form_data, user, metadata, model
        )
        response = await chat_completion_handler(request, form_data, user)
        if is_saved_chat_id(metadata.get("chat_id")) and metadata.get("message_id"):
            try:
                Chats.upsert_message_to_chat_by_id_and_message_id(
                    metadata["chat_id"],
                    metadata["message_id"],
                    {
                        "parentId": metadata.get("parent_message_id"),
                        "model": model_id,
                    },
                )
            except Exception:
                pass

        ctx = build_chat_response_context(
            request,
            form_data,
            user,
            model,
            metadata,
            background_tasks,
            events,
        )
        return await process_chat_response(response, ctx)
    except asyncio.CancelledError:
        log.info("Chat processing was cancelled")
        try:
            event_emitter = get_event_emitter(metadata)
            await asyncio.shield(event_emitter({"type": "chat:tasks:cancel"}))
        except Exception:
            pass
        raise
    except Exception as error:
        log.exception("Error processing chat payload")
        if metadata.get("chat_id") and metadata.get("message_id"):
            try:
                if is_saved_chat_id(metadata.get("chat_id")):
                    Chats.upsert_message_to_chat_by_id_and_message_id(
                        metadata["chat_id"],
                        metadata["message_id"],
                        {
                            "parentId": metadata.get("parent_message_id"),
                            "error": {"content": str(error)},
                        },
                    )
                event_emitter = get_event_emitter(metadata)
                await event_emitter(
                    {
                        "type": "chat:message:error",
                        "data": {"error": {"content": str(error)}},
                    }
                )
                await event_emitter({"type": "chat:tasks:cancel"})
            except Exception:
                pass
        return None
    finally:
        try:
            if metadata.get("chat_id"):
                event_emitter = get_event_emitter(metadata, update_db=False)
                if event_emitter:
                    await event_emitter(
                        {"type": "chat:active", "data": {"active": False}}
                    )
        except Exception as error:
            log.debug("Error emitting chat:active: %s", error)


async def _execute_agent_run(request: Request, run):
    payload = load_agent_run_payload(run.id)
    user = Users.get_user_by_id(run.user_id)
    if user is None:
        raise ValueError("Agent run user not found")

    metadata = payload.get("metadata") or {}
    if not request.app.state.MODELS:
        await get_all_models(request, user=user)
    model = request.app.state.MODELS.get(run.model_id)
    if not isinstance(model, dict):
        raise ValueError("Agent run model not found")

    # The worker's HMAC is not a user identity. Harness receives a signed,
    # run-scoped token. Keep the auxiliary search route immutable in the token
    # as a compatibility path for provider-native search adapters; the normal
    # WangH web tool uses the neutral DSH provider and never mutates it.
    search_route = harness_search_route(request, run)
    token_data = {
        "id": user.id,
        "harness_relay": True,
        "harness_search": search_route is not None,
        "agent_run_id": run.id,
    }
    if search_route is not None:
        token_data.update(
            {
                "search_model_id": search_route["model_id"],
                "search_protocol": search_route["protocol"],
                "search_family": search_route["family"],
                "search_uses_run_model": search_route["uses_run_model"],
            }
        )
    request.state.token = HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials=create_token(data=token_data),
    )

    attach_run_metadata(metadata, run)
    request.state.metadata = metadata
    request.state.agent_runtime_dispatch = True

    return await execute_harness_run(
        request=request,
        run=run,
        user=user,
        model=model,
        payload=payload,
        metadata=metadata,
    )


app.state.agent_execute_run = _execute_agent_run


@app.post("/api/chat/completions")
@app.post("/api/v1/chat/completions")  # Experimental: Compatibility with OpenAI API
async def chat_completion(
    request: Request,
    form_data: dict,
    user=Depends(get_verified_user),
):
    check_credit_by_user_id(user_id=user.id, form_data=form_data, request=request)

    # These endpoints are the deliberately small public-API compatibility
    # shim.  DSH's browser surface uses the chat route with a bound chat/session
    # and does not pass through this branch.  Keep provider request fields
    # untouched for the shim; model access and alias resolution remain WangH's
    # control-plane responsibilities.
    api_compat_path = is_public_api_compat_path(request.url.path)

    if not request.app.state.MODELS:
        await get_all_models(request, user=user)

    model_id = form_data.get("model", None)
    provider_metadata = form_data.get("metadata")
    model_item = form_data.pop("model_item", {})
    tasks = form_data.pop("background_tasks", None)

    if model_item.get("direct", False):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Direct Connections are not supported by Wanglab Harness",
        )

    if not api_compat_path:
        for legacy_key in (
            "filter_ids",
            "skill_ids",
            "tool_servers",
            "terminal_id",
            "features",
            "variables",
        ):
            form_data.pop(legacy_key, None)

    metadata = {}
    try:
        model_info = None
        if model_id not in request.app.state.MODELS:
            raise Exception("Model not found")

        model = request.app.state.MODELS[model_id]
        model_info = Models.get_model_by_id(model_id)

        if not BYPASS_MODEL_ACCESS_CONTROL and (
            user.role != "admin" or not BYPASS_ADMIN_ACCESS_CONTROL
        ):
            check_model_access(user, model, model_info=model_info)

        # Model params: global defaults as base, per-model overrides win
        default_model_params = (
            getattr(request.app.state.config, "DEFAULT_MODEL_PARAMS", None) or {}
        )
        model_info_params = {
            **default_model_params,
            **(
                model_info.params.model_dump()
                if model_info and model_info.params
                else {}
            ),
        }

        # Check base model existence for custom models
        if model_info and model_info.base_model_id:
            base_model_id = model_info.base_model_id
            if base_model_id not in request.app.state.MODELS:
                if ENABLE_CUSTOM_MODEL_FALLBACK:
                    default_models = (
                        request.app.state.config.DEFAULT_MODELS or ""
                    ).split(",")

                    fallback_model_id = (
                        default_models[0].strip() if default_models[0] else None
                    )

                    if (
                        fallback_model_id
                        and fallback_model_id in request.app.state.MODELS
                    ):
                        # Update model and form_data so routing uses the fallback model's type
                        model = request.app.state.MODELS[fallback_model_id]
                        form_data["model"] = fallback_model_id
                    else:
                        raise Exception("Model not found")
                else:
                    raise Exception("Model not found")

        # Chat Params
        stream_delta_chunk_size = form_data.get("params", {}).get(
            "stream_delta_chunk_size"
        )
        reasoning_tags = form_data.get("params", {}).get("reasoning_tags")

        # Model Params
        if not api_compat_path and model_info_params.get("stream_response") is not None:
            form_data["stream"] = model_info_params.get("stream_response")

        if not api_compat_path and model_info_params.get("stream_delta_chunk_size"):
            stream_delta_chunk_size = model_info_params.get("stream_delta_chunk_size")

        if not api_compat_path and model_info_params.get("reasoning_tags") is not None:
            reasoning_tags = model_info_params.get("reasoning_tags")

        metadata = {
            "user_id": user.id,
            "chat_id": form_data.pop("chat_id", None),
            "message_id": form_data.pop("id", None),
            "parent_message": form_data.pop("parent_message", None),
            "parent_message_id": form_data.pop("parent_id", None),
            "session_id": form_data.pop("session_id", None),
            "files": form_data.get("files", None),
            "tool_ids": form_data.get("tool_ids") or [],
            "model": model,
            "params": {
                "stream_delta_chunk_size": stream_delta_chunk_size,
                "reasoning_tags": reasoning_tags,
                "function_calling": "default",
            },
        }
        if provider_metadata is not None and provider_metadata is not metadata:
            # ``metadata`` is reused by the legacy WebUI pipeline as an
            # internal control object.  Retain an API caller's provider
            # metadata separately so the encrypted compatibility snapshot can
            # replay it without confusing WangH ownership fields with wire
            # fields.
            metadata["provider_metadata"] = provider_metadata

        if metadata.get("chat_id") and user:
            chat_id = metadata["chat_id"]
            await verify_chat_ownership(chat_id, user)

            # Project binding is durable chat metadata, not a client-trusted
            # completion field. Resolve it from the owned chat before the
            # WangH runtime creates or resumes a DSH session. Admin access to
            # another user's chat deliberately does not inherit that user's
            # private project context.
            if not (
                chat_id.startswith("channel:")
                or (user.role == "admin" and ENABLE_ADMIN_CHAT_ACCESS)
            ):
                bound_chat = Chats.get_chat_by_id(chat_id)
                if bound_chat is not None and bound_chat.user_id == user.id:
                    metadata["project_id"] = bound_chat.project_id

            if is_saved_chat_id(chat_id):
                # Insert chat files from parent message if any
                parent_message = metadata.get("parent_message") or {}
                parent_message_files = parent_message.get("files", [])
                if parent_message_files:
                    try:
                        Chats.insert_chat_files(
                            chat_id,
                            parent_message.get("id"),
                            [
                                file_item.get("id")
                                for file_item in parent_message_files
                                if file_item.get("type") == "file"
                            ],
                            user.id,
                        )
                    except Exception as e:
                        log.debug(f"Error inserting chat files: {e}")

        request.state.metadata = metadata
        form_data["metadata"] = metadata

    except Exception as e:
        log.debug(f"Error processing chat metadata: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )

    effective_model_id = form_data.get("model") or model_id
    api_request = api_compat_path or not (
        metadata.get("chat_id")
        and metadata.get("message_id")
        and metadata.get("session_id")
    )
    if should_use_agent_runtime(
        model=model,
        chat_id=metadata.get("chat_id"),
        message_id=metadata.get("message_id"),
    ) and not getattr(request.state, "agent_runtime_dispatch", False):
        if not ENABLE_AGENT_RUNTIME:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "Wanglab Harness runtime is unavailable. "
                    "Configure Redis and enable the Agent runtime."
                ),
            )
        run = None
        created = False
        try:
            run, created = prepare_agent_run(
                user_id=user.id,
                chat_id=metadata.get("chat_id"),
                message_id=metadata.get("message_id"),
                model_id=effective_model_id,
                model=model,
                form_data=form_data,
                metadata=metadata,
                api_request=api_request,
            )
            attach_run_metadata(metadata, run)
            if created:
                # The candidate's local dispatcher owns fresh work. Writing
                # the same run to Redis as well leaves an unconsumed queue
                # entry because the Node worker is intentionally disabled.
                # PostgreSQL remains the durable recovery source; use Redis
                # only for deployments without the in-process dispatcher.
                if (
                    getattr(request.app.state, "local_agent_dispatcher", None)
                    is not None
                ):
                    await enqueue_local_agent_run(request.app, run.id)
                else:
                    await enqueue_agent_run(request.app.state.redis, run.id)
        except AgentRunConflict as error:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": error.code,
                    "message": str(error),
                    "run_id": error.run_id,
                    "run_status": error.status,
                },
            ) from error
        except UnsupportedModelProtocol as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "code": "unsupported_model_protocol",
                    "message": str(error),
                },
            ) from error
        except Exception as error:
            if run is not None and created:
                finish_agent_run(
                    {"agent_run_id": run.id, "agent_turn": run.current_turn},
                    "failed",
                    error={"message": str(error)},
                )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Agent runtime unavailable: {error}",
            ) from error

        if api_request:
            return await agent_api_completion_response(
                request,
                run,
                model_id=effective_model_id,
                stream=bool(form_data.get("stream")),
                include_usage=bool(
                    (form_data.get("stream_options") or {}).get("include_usage")
                ),
            )

        run_is_active = run.status in ACTIVE_RUN_STATUSES
        event_emitter = get_event_emitter(metadata, update_db=False)
        if event_emitter:
            await event_emitter(
                {"type": "chat:active", "data": {"active": run_is_active}}
            )
        return {
            "status": True,
            "accepted": run_is_active,
            "completed": run.status == "completed",
            "task_id": run.task_id if run_is_active else None,
            "agent_run_id": run.id,
            "run_status": run.status,
            "idempotent": not created,
        }

    if (
        metadata.get("session_id")
        and metadata.get("chat_id")
        and metadata.get("message_id")
    ):
        # Asynchronous Chat Processing
        task_id, _ = await create_task(
            request.app.state.redis,
            _process_chat_request(
                request,
                form_data,
                user,
                metadata,
                model,
                effective_model_id,
                tasks,
            ),
            id=metadata["chat_id"],
            user_id=user.id,
        )
        # Emit chat:active=true when task starts
        event_emitter = get_event_emitter(metadata, update_db=False)
        if event_emitter:
            await event_emitter({"type": "chat:active", "data": {"active": True}})
        return {"status": True, "task_id": task_id}
    else:
        return await _process_chat_request(
            request,
            form_data,
            user,
            metadata,
            model,
            effective_model_id,
            tasks,
        )


# Alias for chat_completion (Legacy)
generate_chat_completions = chat_completion
generate_chat_completion = chat_completion


##################################
#
# Anthropic Messages API Compatible Endpoint
#
##################################


from open_webui.utils.anthropic import (
    convert_anthropic_to_openai_payload,
    convert_openai_to_anthropic_response,
    openai_stream_to_anthropic_stream,
)
from open_webui.utils.responses_api import (
    chat_response_to_responses,
    chat_stream_to_responses,
    responses_request_to_chat,
)


@app.post("/api/message")
@app.post("/api/v1/messages")  # Anthropic Messages API compatible endpoint
async def generate_messages(
    request: Request,
    form_data: dict,
    user=Depends(get_verified_user),
):
    """
    Anthropic Messages API compatible endpoint.

    Accepts the Anthropic Messages API format, converts internally to OpenAI
    Chat Completions format, routes through the existing chat completion
    handler, then converts the response back to Anthropic Messages format.

    Supports both streaming and non-streaming requests.
    All models configured in Open WebUI are accessible via this endpoint.

    Authentication: Supports both standard Authorization header and
    Anthropic's x-api-key header (via middleware translation).
    """
    # Convert only at the public compatibility boundary.  Keep the original
    # provider envelope in the encrypted run snapshot as well: the DSH
    # session.prompt shim cannot carry arbitrary role/content blocks, but a
    # retry or audit must not lose Anthropic's thinking, cache, tool, or future
    # extension fields while making that projection.
    requested_model = form_data.get("model", "")

    openai_payload = convert_anthropic_to_openai_payload(form_data)
    openai_payload["_wangh_original_request"] = copy.deepcopy(form_data)

    # Route through the existing chat_completion handler
    response = await chat_completion(request, openai_payload, user)

    # Convert response back to Anthropic format
    if isinstance(response, StreamingResponse):
        # Streaming response: wrap the generator to convert SSE format
        return StreamingResponse(
            openai_stream_to_anthropic_stream(
                response.body_iterator, model=requested_model
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
            },
        )
    elif isinstance(response, dict):
        return convert_openai_to_anthropic_response(response, model=requested_model)
    else:
        # Passthrough for error responses (JSONResponse, PlainTextResponse, etc.)
        return response


@app.post("/api/v1/responses")
async def generate_responses(
    request: Request,
    form_data: dict,
    user=Depends(get_verified_user),
):
    """OpenAI Responses API boundary backed by the DSH agent runtime.

    The runtime's durable transport is Chat Completions.  We convert only at
    this public protocol boundary; provider calls and agent-loop semantics
    remain in Wanglab Harness/DSH.  This also keeps response IDs and provider
    usage available to the caller without introducing a second execution path.
    """
    previous_response_id = form_data.get("previous_response_id")
    if previous_response_id is not None:
        if (
            not isinstance(previous_response_id, str)
            or not previous_response_id.strip()
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "type": "invalid_request_error",
                    "code": "invalid_previous_response_id",
                    "message": "previous_response_id must be a non-empty string",
                },
            )
        previous_run = Agents.get_run_by_message_id(
            previous_response_id.strip(),
            user_id=user.id,
        )
        if previous_run is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "type": "invalid_request_error",
                    "code": "invalid_previous_response_id",
                    "message": "previous_response_id was not issued for this user",
                },
            )
    # Keep the exact Responses envelope alongside the compatibility projection
    # so encrypted run payloads remain lossless across retries and recovery.
    chat_payload = responses_request_to_chat(form_data)
    chat_payload["_wangh_original_request"] = copy.deepcopy(form_data)
    response = await chat_completion(request, chat_payload, user)
    if isinstance(response, StreamingResponse):
        return StreamingResponse(
            chat_stream_to_responses(
                response.body_iterator, model=str(form_data.get("model") or "")
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
    if isinstance(response, dict):
        return chat_response_to_responses(response)
    # Preserve HTTP errors from the runtime (JSONResponse/PlainTextResponse)
    # rather than attempting to wrap them as successful Responses objects.
    return response


async def verify_chat_ownership(chat_id: str | None, user):
    if not chat_id:
        return

    if chat_id.startswith("channel:") or (
        not Chats.is_chat_owner(chat_id, user.id)
        and not (user.role == "admin" and ENABLE_ADMIN_CHAT_ACCESS)
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.DEFAULT(),
        )


@app.post("/api/tasks/stop/{task_id}")
async def stop_task_endpoint(
    request: Request, task_id: str, user=Depends(get_verified_user)
):
    if not await _has_task_access(request.app.state.redis, task_id, user):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )

    agent_run = Agents.get_run(task_id=task_id)
    if agent_run is not None:
        if agent_run.user_id != user.id and not (
            user.role == "admin" and ENABLE_ADMIN_CHAT_ACCESS
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=ERROR_MESSAGES.NOT_FOUND,
            )
        run = Agents.request_cancel(task_id=task_id)
        if run:
            await cancel_agent_run(request.app.state.redis, run)
        return {"status": bool(run), "message": "Agent run cancellation requested."}

    try:
        result = await stop_task(request.app.state.redis, task_id)
        return result
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@app.get("/api/tasks")
async def list_tasks_endpoint(request: Request, user=Depends(get_verified_user)):
    task_ids = await list_tasks(request.app.state.redis)
    agent_task_ids = [
        run.task_id
        for run in Agents.list_runs(user.id, limit=200)
        if run.status in ACTIVE_RUN_STATUSES
    ]
    return {
        "tasks": list(
            dict.fromkeys(
                [
                    task_id
                    for task_id in task_ids
                    if await _has_task_access(request.app.state.redis, task_id, user)
                ]
                + agent_task_ids
            )
        )
    }


def _has_task_chat_access(chat_id: str, user) -> bool:
    chat = Chats.get_chat_by_id(chat_id)
    return chat is not None and (
        chat.user_id == user.id or (user.role == "admin" and ENABLE_ADMIN_CHAT_ACCESS)
    )


async def _has_task_access(redis, task_id: str, user) -> bool:
    agent_run = Agents.get_run(task_id=task_id)
    if agent_run is not None:
        return agent_run.user_id == user.id or (
            user.role == "admin" and ENABLE_ADMIN_CHAT_ACCESS
        )

    metadata = await get_task_metadata(redis, task_id)
    if metadata is None:
        return False

    owner_id = metadata.get("user_id")
    if owner_id:
        return owner_id == user.id or (
            user.role == "admin" and ENABLE_ADMIN_CHAT_ACCESS
        )

    # During a rolling upgrade, old Redis records contain only the chat ID.
    item_id = metadata.get("item_id")
    return bool(item_id) and _has_task_chat_access(item_id, user)


@app.get("/api/tasks/chat/{chat_id:path}")
async def list_tasks_by_chat_id_endpoint(
    request: Request, chat_id: str, user=Depends(get_verified_user)
):
    if not _has_task_chat_access(chat_id, user):
        return {"task_ids": []}

    task_ids = await list_task_ids_by_item_id(request.app.state.redis, chat_id)
    task_ids.extend(
        run.task_id
        for run in Agents.list_runs(user.id, chat_id=chat_id, limit=200)
        if run.status in ACTIVE_RUN_STATUSES
    )

    log.debug(f"Task IDs for chat {chat_id}: {task_ids}")
    return {"task_ids": list(dict.fromkeys(task_ids))}


@app.post("/api/tasks/chat/{chat_id:path}/stop")
async def stop_tasks_by_chat_id_endpoint(
    request: Request, chat_id: str, user=Depends(get_verified_user)
):
    if not _has_task_chat_access(chat_id, user):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )

    legacy_result = await stop_item_tasks(request.app.state.redis, chat_id)
    for run in Agents.list_runs(user.id, chat_id=chat_id, limit=200):
        if run.status in ACTIVE_RUN_STATUSES:
            cancelled = Agents.request_cancel(run_id=run.id, user_id=user.id)
            if cancelled:
                await cancel_agent_run(request.app.state.redis, cancelled)
    return legacy_result


##################################
#
# Config Endpoints
#
##################################


@app.get("/api/config")
async def get_app_config(request: Request):
    user = None
    token = None

    auth_header = request.headers.get("Authorization")
    if auth_header:
        cred = get_http_authorization_cred(auth_header)
        if cred:
            token = cred.credentials

    if not token and "token" in request.cookies:
        token = request.cookies.get("token")

    if token:
        try:
            data = decode_token(token)
        except Exception as e:
            log.debug(e)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token",
            )
        if data is not None and "id" in data:
            user = Users.get_user_by_id(data["id"])

    user_count = Users.get_num_users()
    onboarding = False

    if user is None:
        onboarding = user_count == 0

    return {
        **({"onboarding": True} if onboarding else {}),
        "status": True,
        "name": app.state.WEBUI_NAME,
        "version": VERSION,
        "default_locale": str(DEFAULT_LOCALE),
        "oauth": {
            "providers": {
                name: config.get("name", name)
                for name, config in OAUTH_PROVIDERS.items()
            }
        },
        "features": {
            "auth": WEBUI_AUTH,
            "auth_trusted_header": bool(app.state.AUTH_TRUSTED_EMAIL_HEADER),
            "enable_signup_password_confirmation": ENABLE_SIGNUP_PASSWORD_CONFIRMATION,
            "enable_api_keys": app.state.config.ENABLE_API_KEYS,
            "enable_signup": app.state.config.ENABLE_SIGNUP,
            "enable_login_form": app.state.config.ENABLE_LOGIN_FORM,
            "enable_websocket": ENABLE_WEBSOCKET_SUPPORT,
            "enable_version_update_check": ENABLE_VERSION_UPDATE_CHECK,
            "enable_easter_eggs": ENABLE_EASTER_EGGS,
            **(
                {
                    "enable_folders": app.state.config.ENABLE_FOLDERS,
                    "enable_user_webhooks": app.state.config.ENABLE_USER_WEBHOOKS,
                    "enable_admin_export": ENABLE_ADMIN_EXPORT,
                    "enable_admin_chat_access": ENABLE_ADMIN_CHAT_ACCESS,
                    "enable_admin_analytics": ENABLE_ADMIN_ANALYTICS,
                }
                if user is not None
                else {}
            ),
        },
        "ui": {
            "pending_user_overlay_title": app.state.config.PENDING_USER_OVERLAY_TITLE,
            "pending_user_overlay_content": app.state.config.PENDING_USER_OVERLAY_CONTENT,
        },
        **(
            {
                "default_models": app.state.config.DEFAULT_MODELS,
                "default_pinned_models": app.state.config.DEFAULT_PINNED_MODELS,
                "user_count": user_count,
                "agent": {
                    "enabled": ENABLE_AGENT_RUNTIME,
                    "workspace_quota_bytes": AGENT_WORKSPACE_QUOTA_BYTES,
                    "cpu_limit": AGENT_USER_CPU_CORES,
                    "memory_limit": AGENT_USER_MEMORY_BYTES,
                },
                "file": {
                    "image_compression": {
                        "width": app.state.config.FILE_IMAGE_COMPRESSION_WIDTH,
                        "height": app.state.config.FILE_IMAGE_COMPRESSION_HEIGHT,
                    },
                },
                "permissions": {**app.state.config.USER_PERMISSIONS},
                **(
                    {
                        "active_entries": app.state.USER_COUNT,
                    }
                    if user.role == "admin"
                    else {}
                ),
            }
            if user is not None and (user.role in ["admin", "user"])
            else {
                **(
                    {
                        "ui": {
                            "pending_user_overlay_title": app.state.config.PENDING_USER_OVERLAY_TITLE,
                            "pending_user_overlay_content": app.state.config.PENDING_USER_OVERLAY_CONTENT,
                        }
                    }
                    if user and user.role == "pending"
                    else {}
                ),
            }
        ),
    }


class UrlForm(BaseModel):
    url: str


@app.get("/api/webhook")
async def get_webhook_url(user=Depends(get_admin_user)):
    return {
        "url": app.state.config.WEBHOOK_URL,
    }


@app.post("/api/webhook")
async def update_webhook_url(form_data: UrlForm, user=Depends(get_admin_user)):
    app.state.config.WEBHOOK_URL = form_data.url
    app.state.WEBHOOK_URL = app.state.config.WEBHOOK_URL
    return {"url": app.state.config.WEBHOOK_URL}


@app.get("/api/version")
async def get_app_version():
    return {
        "version": VERSION,
        "deployment_id": DEPLOYMENT_ID or WEBUI_BUILD_HASH,
        "build_hash": WEBUI_BUILD_HASH,
    }


@app.get("/api/version/updates")
async def get_app_latest_release_version(user=Depends(get_verified_user)):
    if not ENABLE_VERSION_UPDATE_CHECK:
        log.debug(
            f"Version update check is disabled, returning current version as latest version"
        )
        return {"current": VERSION, "latest": VERSION}
    try:
        timeout = aiohttp.ClientTimeout(total=1)
        async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
            async with session.get(
                "https://api.github.com/repos/ovinc-cn/openwebui/releases/latest",
                ssl=AIOHTTP_CLIENT_SESSION_SSL,
            ) as response:
                response.raise_for_status()
                data = await response.json()
                latest_version = data["tag_name"]

                return {"current": VERSION, "latest": latest_version[1:]}
    except Exception as e:
        log.debug(e)
        return {"current": VERSION, "latest": VERSION}


@app.get("/api/changelog")
async def get_app_changelog():
    return CHANGELOG


@app.get("/api/usage")
async def get_current_usage(user=Depends(get_verified_user)):
    """
    Get current usage statistics for Open WebUI.
    This is an experimental endpoint and subject to change.
    """
    try:
        # Only allow admins to access this endpoint
        if user.role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied. Only administrators can view usage statistics.",
            )

        return {
            "model_ids": get_models_in_use(),
            "user_count": Users.get_active_user_count(),
        }
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Error getting usage statistics: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")


############################
# OAuth Login & Callback
############################


try:
    if ENABLE_STAR_SESSIONS_MIDDLEWARE:
        redis_session_store = RedisStore(
            url=REDIS_URL,
            prefix=(f"{REDIS_KEY_PREFIX}:session:" if REDIS_KEY_PREFIX else "session:"),
        )

        app.add_middleware(SessionAutoloadMiddleware)
        app.add_middleware(
            StarSessionsMiddleware,
            store=redis_session_store,
            cookie_name="owui-session",
            cookie_same_site=WEBUI_SESSION_COOKIE_SAME_SITE,
            cookie_https_only=WEBUI_SESSION_COOKIE_SECURE,
        )
        log.info("Using Redis for session")
    else:
        raise ValueError("No Redis URL provided")
except Exception as e:
    app.add_middleware(
        SessionMiddleware,
        secret_key=WEBUI_SECRET_KEY,
        session_cookie="owui-session",
        same_site=WEBUI_SESSION_COOKIE_SAME_SITE,
        https_only=WEBUI_SESSION_COOKIE_SECURE,
    )


@app.get("/oauth/{provider}/login")
async def oauth_login(provider: str, request: Request):
    return await oauth_manager.handle_login(request, provider)


# OAuth login logic is as follows:
# 1. Attempt to find a user with matching subject ID, tied to the provider
# 2. If OAUTH_MERGE_ACCOUNTS_BY_EMAIL is true, find a user with the email address provided via OAuth
#    - This is considered insecure in general, as OAuth providers do not always verify email addresses
# 3. If there is no user, and ENABLE_OAUTH_SIGNUP is true, create a user
#    - Email addresses are considered unique, so we fail registration if the email address is already taken
@app.get("/oauth/{provider}/login/callback")
@app.get("/oauth/{provider}/callback")  # Legacy endpoint
async def oauth_login_callback(
    provider: str,
    request: Request,
    response: Response,
    db: Session = Depends(get_session),
):
    return await oauth_manager.handle_callback(request, provider, response, db=db)


@app.get("/manifest.json")
async def get_manifest_json():
    if app.state.EXTERNAL_PWA_MANIFEST_URL:
        return requests.get(app.state.EXTERNAL_PWA_MANIFEST_URL).json()
    else:
        return {
            "name": app.state.WEBUI_NAME,
            "short_name": app.state.WEBUI_NAME,
            "description": f"{app.state.WEBUI_NAME} is an open, extensible, user-friendly interface for AI that adapts to your workflow.",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#343541",
            "icons": [
                {
                    "src": "/static/logo.png",
                    "type": "image/png",
                    "sizes": "500x500",
                    "purpose": "any",
                },
                {
                    "src": "/static/logo.png",
                    "type": "image/png",
                    "sizes": "500x500",
                    "purpose": "maskable",
                },
            ],
            "share_target": {
                "action": "/",
                "method": "GET",
                "params": {"text": "shared"},
            },
        }


@app.get("/opensearch.xml")
async def get_opensearch_xml():
    xml_content = rf"""
    <OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/" xmlns:moz="http://www.mozilla.org/2006/browser/search/">
    <ShortName>{app.state.WEBUI_NAME}</ShortName>
    <Description>Search {app.state.WEBUI_NAME}</Description>
    <InputEncoding>UTF-8</InputEncoding>
    <Image width="16" height="16" type="image/x-icon">{app.state.config.WEBUI_URL}/static/favicon.png</Image>
    <Url type="text/html" method="get" template="{app.state.config.WEBUI_URL}/?q={"{searchTerms}"}"/>
    <moz:SearchForm>{app.state.config.WEBUI_URL}</moz:SearchForm>
    </OpenSearchDescription>
    """
    return Response(content=xml_content, media_type="application/xml")


@app.get("/health")
async def healthcheck():
    return {"status": True}


def _sync_db_ping() -> None:
    ScopedSession.execute(text("SELECT 1;")).all()


@app.get("/health/db")
async def healthcheck_with_db():
    await asyncio.to_thread(_sync_db_ping)
    return {"status": True}


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/cache/{path:path}")
async def serve_cache_file(
    path: str,
    user=Depends(get_verified_user),
):
    file_path = os.path.abspath(os.path.join(CACHE_DIR, path))
    # prevent path traversal
    cache_root = os.path.abspath(CACHE_DIR) + os.sep
    if not file_path.startswith(cache_root):
        raise HTTPException(status_code=404, detail="File not found")
    if not os.path.isfile(file_path):
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(file_path)


def swagger_ui_html(*args, **kwargs):
    return get_swagger_ui_html(
        *args,
        **kwargs,
        swagger_js_url="/static/swagger-ui/swagger-ui-bundle.js",
        swagger_css_url="/static/swagger-ui/swagger-ui.css",
        swagger_favicon_url="/static/swagger-ui/favicon.png",
    )


applications.get_swagger_ui_html = swagger_ui_html

if os.path.exists(FRONTEND_BUILD_DIR):
    mimetypes.add_type("text/javascript", ".js")
    app.mount(
        "/",
        SPAStaticFiles(directory=FRONTEND_BUILD_DIR, html=True),
        name="spa-static-files",
    )
else:
    log.warning(
        f"Frontend build directory not found at '{FRONTEND_BUILD_DIR}'. Serving API only."
    )
