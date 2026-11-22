import logging
import asyncio
import time
from decimal import Decimal
from typing import Optional, List
from sqlalchemy.orm import Session
import base64
import io


from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import Response, StreamingResponse, FileResponse
from pydantic import BaseModel, ConfigDict


from open_webui.models.auths import Auths
from open_webui.models.oauth_sessions import OAuthSessions

from open_webui.models.groups import Groups
from open_webui.models.chats import Chats
from open_webui.models.credits import (
    Credits,
    SetCreditForm,
    SetCreditFormDetail,
    AddCreditForm,
)
from open_webui.models.users import (
    AdminUserLookupListResponse,
    UserModel,
    UserGroupIdsModel,
    UserGroupIdsListResponse,
    UserInfoResponse,
    UserInfoListResponse,
    UserRoleUpdateForm,
    Users,
    UserSettings,
    UserUpdateForm,
    UserCreditUpdateForm,
    MODEL_PREFERENCES_VERSION,
)
from open_webui.models.subscriptions import (
    UserSubscription,
    UserSubscriptionModel,
)
from open_webui.utils.subscription_schedule import get_balance_reset_info

from open_webui.constants import ERROR_MESSAGES
from open_webui.env import STATIC_DIR
from open_webui.internal.db import get_session
from open_webui.utils.validate import PROFILE_IMAGE_ALLOWED_MIME_TYPES


from open_webui.utils.auth import (
    get_admin_user,
    get_password_hash,
    get_verified_user,
    validate_password,
)
from open_webui.utils.access_control import get_permissions

log = logging.getLogger(__name__)

router = APIRouter()

FORCED_TRUE_UI_SETTINGS = {
    "chatFadeStreamingText": True,
    "insertSuggestionPrompt": True,
}


def apply_forced_ui_settings(user_settings: Optional[dict]) -> dict:
    normalized_settings = dict(user_settings or {})
    ui_settings = dict(normalized_settings.get("ui") or {})
    ui_settings.pop("toolServers", None)
    ui_settings.pop("terminalServers", None)
    ui_settings.pop("directConnections", None)
    ui_settings.update(FORCED_TRUE_UI_SETTINGS)
    normalized_settings["ui"] = ui_settings
    return normalized_settings


def _initialize_model_preferences(request: Request, user, db: Session):
    if (dict(user.settings or {}).get("ui") or {}).get(
        "modelPreferencesVersion"
    ) == MODEL_PREFERENCES_VERSION:
        return user
    from open_webui.routers.dsh_web import _authorized_model_catalog, _resolve_authorized_model_id

    catalog = _authorized_model_catalog(request, user)
    if not catalog:
        return user
    config = request.app.state.config

    def allowed_defaults(value):
        candidates = value.split(",") if isinstance(value, str) else value or []
        resolved = (
            _resolve_authorized_model_id(catalog, str(candidate).strip())
            for candidate in candidates
        )
        return list(dict.fromkeys(model_id for model_id in resolved if model_id))

    defaults = allowed_defaults(config.DEFAULT_MODELS)
    pinned = allowed_defaults(config.DEFAULT_PINNED_MODELS)
    if not defaults:
        defaults = list(catalog)[:1]
    return Users.initialize_model_preferences_by_id(user.id, defaults, pinned, db=db)


############################
# GetUsers
############################


PAGE_ITEM_COUNT = 30


@router.get("/", response_model=UserGroupIdsListResponse)
async def get_users(
    query: Optional[str] = None,
    subscription_status: Optional[str] = None,
    subscription_soon_days: Optional[int] = None,
    order_by: Optional[str] = None,
    direction: Optional[str] = None,
    page: Optional[int] = 1,
    user=Depends(get_admin_user),
    db: Session = Depends(get_session),
):
    limit = PAGE_ITEM_COUNT

    page = max(1, page)
    skip = (page - 1) * limit

    filter = {}
    if query:
        filter["query"] = query
    if subscription_status:
        filter["subscription_status"] = subscription_status
    if subscription_soon_days is not None:
        filter["subscription_soon_days"] = subscription_soon_days
    if order_by:
        filter["order_by"] = order_by
    if direction:
        filter["direction"] = direction

    result = Users.get_users(filter=filter, skip=skip, limit=limit, db=db)

    users = result["users"]
    total = result["total"]

    user_ids = [user.id for user in users]
    user_groups = Groups.get_groups_by_member_ids(user_ids, db=db)
    research_groups = Groups.get_groups_by_member_ids(user_ids, db=db, research=True)

    # Fetch subscriptions for all users in a single query
    subscription_rows = (
        db.query(UserSubscription)
        .filter(UserSubscription.user_id.in_(user_ids))
        .all()
    )
    subscription_map = {row.user_id: row for row in subscription_rows}
    now = int(time.time())

    def _format_decimal_str(value):
        if value is None:
            return None
        try:
            s = format(value, "f")
            if "." in s:
                s = s.rstrip("0").rstrip(".")
            return s
        except Exception:
            return str(value)

    subscription_summary_map = {}
    for uid, row in subscription_map.items():
        try:
            sub_model = UserSubscriptionModel.model_validate(row)
        except Exception:
            continue

        sub_status = "expired" if sub_model.ends_at <= now else "active"

        balance_reset = get_balance_reset_info(sub_model, now) or None
        if balance_reset and balance_reset.get("reset_credit") is not None:
            balance_reset = {
                **balance_reset,
                "reset_credit": _format_decimal_str(balance_reset.get("reset_credit")),
            }

        subscription_summary_map[uid] = {
            "plan": sub_model.plan,
            "status": sub_status,
            "starts_at": sub_model.starts_at,
            "ends_at": sub_model.ends_at,
            "remaining_seconds": max(0, sub_model.ends_at - now) if sub_status == "active" else 0,
            "balance_reset": balance_reset,
        }

    credit_map = {
        credit.user_id: {"credit": "%.4f" % credit.credit}
        for credit in Credits.list_credits_by_user_id(
            user_ids=(user.id for user in users)
        )
    }
    for user in users:
        setattr(user, "credit", credit_map.get(user.id, {}).get("credit", 0))
        setattr(user, "subscription", subscription_summary_map.get(user.id, None))

    return {
        "users": [
            UserGroupIdsModel(
                **{
                    **user.model_dump(),
                    "group_ids": [group.id for group in user_groups.get(user.id, [])],
                    "research_group_ids": [group.id for group in research_groups.get(user.id, [])],
                }
            )
            for user in users
        ],
        "total": total,
    }


@router.get("/all", response_model=AdminUserLookupListResponse)
async def get_all_users(
    user=Depends(get_admin_user),
    db: Session = Depends(get_session),
):
    return Users.get_users(db=db)


@router.get("/search", response_model=UserInfoListResponse)
async def search_users(
    query: Optional[str] = None,
    order_by: Optional[str] = None,
    direction: Optional[str] = None,
    page: Optional[int] = 1,
    exclude_pending: bool = False,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    limit = PAGE_ITEM_COUNT

    page = max(1, page)
    skip = (page - 1) * limit

    filter = {}
    if query:
        filter["query"] = query
    if order_by:
        filter["order_by"] = order_by
    if direction:
        filter["direction"] = direction
    if exclude_pending:
        filter["roles"] = ["!pending"]

    return Users.get_users(filter=filter, skip=skip, limit=limit, db=db)


############################
# User Groups
############################


@router.get("/groups")
async def get_user_groups(
    user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    return Groups.get_groups_by_member_id(user.id, db=db)


############################
# User Permissions
############################


@router.get("/permissions")
async def get_user_permissisions(
    request: Request,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    user_permissions = get_permissions(
        user.id, request.app.state.config.USER_PERMISSIONS, db=db
    )

    return UserPermissions(
        workspace=WorkspacePermissions(**user_permissions.get("workspace", {})),
        sharing=SharingPermissions(**user_permissions.get("sharing", {})),
        access_grants=AccessGrantsPermissions(
            **user_permissions.get("access_grants", {})
        ),
        chat=ChatPermissions(**user_permissions.get("chat", {})),
        features=FeaturesPermissions(**user_permissions.get("features", {})),
        settings=SettingsPermissions(**user_permissions.get("settings", {})),
    ).model_dump()


############################
# User Default Permissions
############################
class WorkspacePermissions(BaseModel):
    models: bool = False


class SharingPermissions(BaseModel):
    models: bool = False
    public_models: bool = False


class AccessGrantsPermissions(BaseModel):
    allow_users: bool = True


class ChatPermissions(BaseModel):
    controls: bool = True
    params: bool = True
    delete: bool = True
    delete_message: bool = True
    regenerate_response: bool = True
    edit: bool = True
    share: bool = True
    export: bool = True
    multiple_models: bool = True


class FeaturesPermissions(BaseModel):
    api_keys: bool = False
    folders: bool = True


class SettingsPermissions(BaseModel):
    interface: bool = True


class UserPermissions(BaseModel):
    workspace: WorkspacePermissions
    sharing: SharingPermissions
    access_grants: AccessGrantsPermissions
    chat: ChatPermissions
    features: FeaturesPermissions
    settings: SettingsPermissions


@router.get("/default/permissions", response_model=UserPermissions)
async def get_default_user_permissions(request: Request, user=Depends(get_admin_user)):
    return {
        "workspace": WorkspacePermissions(
            **request.app.state.config.USER_PERMISSIONS.get("workspace", {})
        ),
        "sharing": SharingPermissions(
            **request.app.state.config.USER_PERMISSIONS.get("sharing", {})
        ),
        "access_grants": AccessGrantsPermissions(
            **request.app.state.config.USER_PERMISSIONS.get("access_grants", {})
        ),
        "chat": ChatPermissions(
            **request.app.state.config.USER_PERMISSIONS.get("chat", {})
        ),
        "features": FeaturesPermissions(
            **request.app.state.config.USER_PERMISSIONS.get("features", {})
        ),
        "settings": SettingsPermissions(
            **request.app.state.config.USER_PERMISSIONS.get("settings", {})
        ),
    }


@router.post("/default/permissions")
async def update_default_user_permissions(
    request: Request, form_data: UserPermissions, user=Depends(get_admin_user)
):
    request.app.state.config.USER_PERMISSIONS = form_data.model_dump()
    return request.app.state.config.USER_PERMISSIONS


############################
# GetUserSettingsBySessionUser
############################


@router.get("/user/settings", response_model=Optional[UserSettings])
async def get_user_settings_by_session_user(
    request: Request, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    user = Users.get_user_by_id(user.id, db=db)
    if user:
        user = _initialize_model_preferences(request, user, db)
        return apply_forced_ui_settings(user.settings)
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ERROR_MESSAGES.USER_NOT_FOUND,
        )


############################
# UpdateUserSettingsBySessionUser
############################


@router.post("/user/settings/update", response_model=UserSettings)
async def update_user_settings_by_session_user(
    request: Request,
    form_data: UserSettings,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    current = _initialize_model_preferences(request, Users.get_user_by_id(user.id, db=db), db)
    incoming = form_data.model_dump(exclude_unset=True)
    if "ui" in incoming:
        ui = dict(incoming.get("ui") or {})
        # An old open tab cannot overwrite the release reset with stale pins.
        if ui.get("modelPreferencesVersion") != MODEL_PREFERENCES_VERSION:
            for key in ("models", "pinnedModels", "modelOrder"):
                ui.pop(key, None)
        ui["modelPreferencesVersion"] = MODEL_PREFERENCES_VERSION
        incoming["ui"] = {**(dict(current.settings or {}).get("ui") or {}), **ui}
    updated_user_settings = apply_forced_ui_settings({**dict(current.settings or {}), **incoming})

    user = Users.update_user_settings_by_id(user.id, updated_user_settings, db=db)
    if user:
        return user.settings
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ERROR_MESSAGES.USER_NOT_FOUND,
        )


############################
# GetUserInfoBySessionUser
############################


@router.get("/user/info", response_model=Optional[dict])
async def get_user_info_by_session_user(
    user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    user = Users.get_user_by_id(user.id, db=db)
    if user:
        return user.info
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ERROR_MESSAGES.USER_NOT_FOUND,
        )


############################
# UpdateUserInfoBySessionUser
############################


@router.post("/user/info/update", response_model=Optional[dict])
async def update_user_info_by_session_user(
    form_data: dict, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    user = Users.get_user_by_id(user.id, db=db)
    if user:
        if user.info is None:
            user.info = {}

        user = Users.update_user_by_id(
            user.id, {"info": {**user.info, **form_data}}, db=db
        )
        if user:
            return user.info
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERROR_MESSAGES.USER_NOT_FOUND,
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ERROR_MESSAGES.USER_NOT_FOUND,
        )


############################
# GetUserById
############################


class UserActiveResponse(BaseModel):
    name: str
    profile_image_url: Optional[str] = None
    groups: Optional[list] = []

    is_active: bool
    model_config = ConfigDict(extra="allow")


@router.get("/{user_id}", response_model=UserActiveResponse)
async def get_user_by_id(
    user_id: str, user=Depends(get_admin_user), db: Session = Depends(get_session)
):
    # Check if user_id is a shared chat
    # If it is, get the user_id from the chat
    if user_id.startswith("shared-"):
        chat_id = user_id.replace("shared-", "")
        chat = Chats.get_chat_by_id(chat_id)
        if chat:
            user_id = chat.user_id
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERROR_MESSAGES.USER_NOT_FOUND,
            )

    user = Users.get_user_by_id(user_id, db=db)
    if user:
        groups = Groups.get_groups_by_member_id(user_id, db=db)
        credit_info = Credits.get_credit_by_user_id(user_id=user_id)
        credit_value = (
            "%.4f" % credit_info.credit
            if credit_info and credit_info.credit is not None
            else "0"
        )
        return UserActiveResponse(
            **{
                **user.model_dump(),
                "groups": [{"id": group.id, "name": group.name} for group in groups],
                "is_active": Users.is_user_active(user_id, db=db),
                "credit": credit_value,
            }
        )
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ERROR_MESSAGES.USER_NOT_FOUND,
        )


@router.get("/{user_id}/info", response_model=UserInfoResponse)
async def get_user_info_by_id(
    user_id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    user = Users.get_user_by_id(user_id, db=db)
    if user:
        groups = Groups.get_groups_by_member_id(user_id, db=db)
        return UserInfoResponse(
            **{
                **user.model_dump(),
                "groups": [{"id": group.id, "name": group.name} for group in groups],
                "is_active": Users.is_user_active(user_id, db=db),
            }
        )
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ERROR_MESSAGES.USER_NOT_FOUND,
        )


@router.get("/{user_id}/oauth/sessions")
async def get_user_oauth_sessions_by_id(
    user_id: str, user=Depends(get_admin_user), db: Session = Depends(get_session)
):
    sessions = OAuthSessions.get_sessions_by_user_id(user_id, db=db)
    if sessions and len(sessions) > 0:
        return sessions
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ERROR_MESSAGES.USER_NOT_FOUND,
        )


############################
# GetUserProfileImageById
############################


@router.get("/{user_id}/profile/image")
def get_user_profile_image_by_id(user_id: str, user=Depends(get_verified_user)):
    user = Users.get_user_by_id(user_id)
    if user:
        if user.profile_image_url:
            # check if it's url or base64
            if user.profile_image_url.startswith("http"):
                return Response(
                    status_code=status.HTTP_302_FOUND,
                    headers={"Location": user.profile_image_url},
                )
            elif user.profile_image_url.startswith("data:image"):
                try:
                    header, base64_data = user.profile_image_url.split(",", 1)
                    image_data = base64.b64decode(base64_data)
                    image_buffer = io.BytesIO(image_data)
                    media_type = header.split(";")[0].lstrip("data:").lower()

                    if media_type not in PROFILE_IMAGE_ALLOWED_MIME_TYPES:
                        return FileResponse(f"{STATIC_DIR}/user.png")

                    return StreamingResponse(
                        image_buffer,
                        media_type=media_type,
                        headers={
                            "Content-Disposition": "inline",
                            "X-Content-Type-Options": "nosniff",
                        },
                    )
                except Exception as e:
                    pass
        return FileResponse(f"{STATIC_DIR}/user.png")
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ERROR_MESSAGES.USER_NOT_FOUND,
        )


############################
# GetUserActiveStatusById
############################


@router.get("/{user_id}/active", response_model=dict)
async def get_user_active_status_by_id(
    user_id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    return {
        "active": Users.is_user_active(user_id, db=db),
    }


############################
# UpdateUserById
############################


@router.post("/{user_id}/update", response_model=Optional[UserModel])
async def update_user_by_id(
    request: Request,
    user_id: str,
    form_data: UserUpdateForm,
    session_user=Depends(get_admin_user),
    db: Session = Depends(get_session),
):
    # Prevent modification of the primary admin user by other admins
    try:
        first_user = Users.get_first_user(db=db)
        if first_user:
            if user_id == first_user.id:
                if session_user.id != user_id:
                    # If the user trying to update is the primary admin, and they are not the primary admin themselves
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=ERROR_MESSAGES.ACTION_PROHIBITED,
                    )

                if form_data.role != "admin":
                    # If the primary admin is trying to change their own role, prevent it
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=ERROR_MESSAGES.ACTION_PROHIBITED,
                    )

    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Error checking primary admin status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not verify primary admin status.",
        )

    user = Users.get_user_by_id(user_id, db=db)

    if user:
        if form_data.email.lower() != user.email:
            email_user = Users.get_user_by_email(form_data.email.lower(), db=db)
            if email_user:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=ERROR_MESSAGES.EMAIL_TAKEN,
                )

        if form_data.password:
            try:
                validate_password(form_data.password)
            except Exception as e:
                raise HTTPException(400, detail=str(e))

            hashed = get_password_hash(form_data.password)
            Auths.update_user_password_by_id(user_id, hashed, db=db)

        Auths.update_email_by_id(user_id, form_data.email.lower(), db=db)
        updated_user = Users.update_user_by_id(
            user_id,
            {
                "role": form_data.role,
                "name": form_data.name,
                "email": form_data.email.lower(),
                "profile_image_url": form_data.profile_image_url,
                "aliases": form_data.aliases,
                "user_tags": form_data.user_tags,
            },
            db=db,
        )

        if form_data.credit is not None:
            credit = Credits.set_credit_by_user_id(
                SetCreditForm(
                    user_id=user_id,
                    credit=Decimal(form_data.credit),
                    detail=SetCreditFormDetail(
                        api_path=str(request.url),
                        api_params={"credit": form_data.credit},
                        desc=f"updated by {session_user.name}",
                    ),
                )
            )
            setattr(updated_user, "credit", "%.4f" % credit.credit)

        if updated_user:
            if updated_user.role != user.role:
                # SESSION_POOL caches the old role; force re-authentication
                # so a demoted account cannot keep live sockets (977d638af).
                from open_webui.socket.main import disconnect_user_sessions

                await disconnect_user_sessions(user_id)
            return updated_user

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ERROR_MESSAGES.DEFAULT(),
        )

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=ERROR_MESSAGES.USER_NOT_FOUND,
    )


############################
# UpdateCreditByUserId
############################


@router.put("/{user_id}/credit", response_model=Optional[UserModel])
async def update_credit_by_user_id(
    request: Request,
    user_id: str,
    form_data: UserCreditUpdateForm,
    session_user: UserModel = Depends(get_admin_user),
) -> Response:
    user = Users.get_user_by_id(user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.USER_NOT_FOUND,
        )

    if form_data.amount is None and form_data.credit is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="amount or credit must be specified",
        )

    params = {
        "user_id": user_id,
        "detail": SetCreditFormDetail(
            api_path=str(request.url),
            api_params=form_data.model_dump(),
            desc=form_data.remark or f"updated by {session_user.name}",
        ),
    }

    if form_data.credit is not None:
        params["credit"] = Decimal(form_data.credit)
        Credits.set_credit_by_user_id(form_data=SetCreditForm(**params))
    elif form_data.amount is not None:
        params["amount"] = Decimal(form_data.amount)
        Credits.add_credit_by_user_id(form_data=AddCreditForm(**params))

    return Response(status_code=status.HTTP_204_NO_CONTENT)


############################
# DeleteUserById
############################


@router.delete("/{user_id}", response_model=bool)
async def delete_user_by_id(
    user_id: str,
    request: Request,
    user=Depends(get_admin_user),
    db: Session = Depends(get_session),
):
    # Prevent deletion of the primary admin user
    try:
        first_user = Users.get_first_user(db=db)
        if first_user and user_id == first_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=ERROR_MESSAGES.ACTION_PROHIBITED,
            )
    except Exception as e:
        log.error(f"Error checking primary admin status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not verify primary admin status.",
        )

    if user.id != user_id:
        # Each thread owns its database session. Large deletes must not block
        # the event loop serving WebSockets and the rest of the application.
        result = await asyncio.to_thread(Auths.delete_auth_by_id, user_id)

        if result:
            from open_webui.socket.main import disconnect_user_sessions

            await disconnect_user_sessions(user_id)
            return True

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=ERROR_MESSAGES.DELETE_USER_ERROR,
        )

    # Prevent self-deletion
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=ERROR_MESSAGES.ACTION_PROHIBITED,
    )


############################
# GetUserGroupsById
############################


@router.get("/{user_id}/groups")
async def get_user_groups_by_id(
    user_id: str, user=Depends(get_admin_user), db: Session = Depends(get_session)
):
    return Groups.get_groups_by_member_id(user_id, db=db)
