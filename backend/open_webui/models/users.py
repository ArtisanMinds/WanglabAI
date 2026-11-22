import copy
import time
from typing import Callable, Optional

from sqlalchemy.orm import Session, defer
from open_webui.internal.db import Base, JSONField, get_db, get_db_context

from open_webui.env import DATABASE_USER_ACTIVE_STATUS_UPDATE_INTERVAL

from open_webui.models.chats import Chats
from open_webui.models.groups import Groups, Group, GroupMember, permission_group_condition, permission_group_ids_for_user
from open_webui.models.credits import Credit

from open_webui.utils.misc import throttle
from open_webui.utils.validate import validate_profile_image_url

from pydantic import BaseModel, ConfigDict, field_validator, model_validator
from sqlalchemy import (
    BigInteger,
    JSON,
    Column,
    String,
    Boolean,
    Text,
    Date,
    exists,
    select,
)
from sqlalchemy import or_, case, func
from sqlalchemy.dialects.postgresql import JSONB

import datetime


MODEL_PREFERENCES_VERSION = "0.7.0-model-defaults-1"

# These exact pairs were assigned by earlier releases. A different model,
# pin set, or pin order means the user has made a choice and must be preserved.
LEGACY_DEFAULT_MODEL_PREFERENCES = {
    (("ChatGPT 5.6 sol",), ("ChatGPT 5.6 sol",)),
    (("gpt-6-sol",), ("gpt-6-sol",)),
    (
        ("deepseek-flash",),
        ("deepseek-flash", "gpt-6-astra", "ChatGPT 5.6 sol"),
    ),
}


def _model_preference_pair(ui: dict) -> Optional[tuple[tuple[str, ...], tuple[str, ...]]]:
    models = ui.get("models")
    pinned_models = ui.get("pinnedModels")
    if not isinstance(models, list) or not isinstance(pinned_models, list):
        return None
    return (
        tuple(str(model_id) for model_id in models),
        tuple(str(model_id) for model_id in pinned_models),
    )


def _begin_sqlite_write(session: Session) -> None:
    """Lock SQLite before reading JSON that this transaction will replace."""

    if session.get_bind().dialect.name != "sqlite":
        return
    connection = session.connection()
    if not getattr(connection.connection, "in_transaction", False):
        connection.exec_driver_sql("BEGIN IMMEDIATE")

####################
# User DB Schema
####################


class UserSettings(BaseModel):
    ui: Optional[dict] = {}
    model_config = ConfigDict(extra="allow")

    @field_validator("ui", mode="before")
    @classmethod
    def remove_retired_notification_setting(cls, value):
        if isinstance(value, dict):
            return {key: item for key, item in value.items() if key != "notificationEnabled"}
        return value


class User(Base):
    __tablename__ = "user"

    id = Column(String, primary_key=True, unique=True)
    email = Column(String, unique=True)
    username = Column(String(50), nullable=True)
    role = Column(String)

    name = Column(String)
    aliases = Column(Text, nullable=True)
    user_tags = Column(Text, nullable=True)

    profile_image_url = Column(Text)
    profile_banner_image_url = Column(Text, nullable=True)

    bio = Column(Text, nullable=True)
    gender = Column(Text, nullable=True)
    date_of_birth = Column(Date, nullable=True)
    timezone = Column(String, nullable=True)

    presence_state = Column(String, nullable=True)
    status_emoji = Column(String, nullable=True)
    status_message = Column(Text, nullable=True)
    status_expires_at = Column(BigInteger, nullable=True)

    info = Column(JSON, nullable=True)
    settings = Column(JSON, nullable=True)

    oauth = Column(JSON, nullable=True)
    scim = Column(JSON, nullable=True)

    last_active_at = Column(BigInteger)
    updated_at = Column(BigInteger)
    created_at = Column(BigInteger)


class UserModel(BaseModel):
    id: str

    email: str
    username: Optional[str] = None
    role: str = "pending"

    name: str
    aliases: Optional[str] = None
    user_tags: Optional[str] = None

    profile_image_url: Optional[str] = None
    profile_banner_image_url: Optional[str] = None

    bio: Optional[str] = None
    gender: Optional[str] = None
    date_of_birth: Optional[datetime.date] = None
    timezone: Optional[str] = None

    presence_state: Optional[str] = None
    status_emoji: Optional[str] = None
    status_message: Optional[str] = None
    status_expires_at: Optional[int] = None

    info: Optional[dict] = None
    settings: Optional[UserSettings] = None

    oauth: Optional[dict] = None
    scim: Optional[dict] = None

    last_active_at: int  # timestamp in epoch
    updated_at: int  # timestamp in epoch
    created_at: int  # timestamp in epoch

    model_config = ConfigDict(from_attributes=True, extra="allow")

    @model_validator(mode="after")
    def set_profile_image_url(self):
        if not self.profile_image_url:
            self.profile_image_url = f"/api/v1/users/{self.id}/profile/image"
        return self


class UserStatusModel(UserModel):
    is_active: bool = False

    model_config = ConfigDict(from_attributes=True)


class ApiKey(Base):
    __tablename__ = "api_key"

    id = Column(Text, primary_key=True, unique=True)
    user_id = Column(Text, nullable=False)
    key = Column(Text, unique=True, nullable=False)
    data = Column(JSON, nullable=True)
    expires_at = Column(BigInteger, nullable=True)
    last_used_at = Column(BigInteger, nullable=True)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)


class ApiKeyModel(BaseModel):
    id: str
    user_id: str
    key: str
    data: Optional[dict] = None
    expires_at: Optional[int] = None
    last_used_at: Optional[int] = None
    created_at: int  # timestamp in epoch
    updated_at: int  # timestamp in epoch

    model_config = ConfigDict(from_attributes=True)


####################
# Forms
####################


class UpdateProfileForm(BaseModel):
    profile_image_url: str
    name: str
    bio: Optional[str] = None
    gender: Optional[str] = None
    date_of_birth: Optional[datetime.date] = None

    @field_validator("profile_image_url")
    @classmethod
    def check_profile_image_url(cls, v: str) -> str:
        return validate_profile_image_url(v)


class UserGroupIdsModel(UserModel):
    group_ids: list[str] = []
    research_group_ids: list[str] = []


class UserModelResponse(UserModel):
    model_config = ConfigDict(extra="allow")


class UserListResponse(BaseModel):
    users: list[UserModelResponse]
    total: int


class UserGroupIdsListResponse(BaseModel):
    users: list[UserGroupIdsModel]
    total: int


class UserStatus(BaseModel):
    status_emoji: Optional[str] = None
    status_message: Optional[str] = None
    status_expires_at: Optional[int] = None


class UserInfoResponse(UserStatus):
    id: str
    name: str
    email: str
    role: str
    bio: Optional[str] = None
    groups: Optional[list] = []
    is_active: bool = False


class UserIdNameResponse(BaseModel):
    id: str
    name: str


class UserIdNameStatusResponse(UserStatus):
    id: str
    name: str
    is_active: Optional[bool] = None


class UserInfoListResponse(BaseModel):
    users: list[UserInfoResponse]
    total: int


class AdminUserLookupResponse(BaseModel):
    id: str
    name: str
    email: str
    role: str
    aliases: Optional[str] = None
    user_tags: Optional[str] = None


class AdminUserLookupListResponse(BaseModel):
    users: list[AdminUserLookupResponse]
    total: int


class UserIdNameListResponse(BaseModel):
    users: list[UserIdNameResponse]
    total: int


class UserNameResponse(BaseModel):
    id: str
    name: str
    role: str


class UserResponse(UserNameResponse):
    email: str


class UserProfileImageResponse(UserNameResponse):
    email: str
    profile_image_url: str


class UserRoleUpdateForm(BaseModel):
    id: str
    role: str


class UserUpdateForm(BaseModel):
    role: str
    name: str
    email: str
    profile_image_url: str
    password: Optional[str] = None
    credit: Optional[float] = None
    aliases: Optional[str] = None
    user_tags: Optional[str] = None

    @field_validator("profile_image_url")
    @classmethod
    def check_profile_image_url(cls, v: str) -> str:
        return validate_profile_image_url(v)


class UserCreditUpdateForm(BaseModel):
    amount: Optional[float] = None
    credit: Optional[float] = None
    remark: Optional[str] = None


def detach_writing_chats(db, rows):
    """Drop writing-project conversation links in the same transaction as chat deletion."""
    deleted: dict[str, set] = {}
    for row in rows:
        if not row.user_id.startswith("shared-"):
            deleted.setdefault(row.user_id, set()).add(row.id)
    if not deleted:
        return
    for user in db.query(User).filter(User.id.in_(sorted(deleted))).order_by(User.id).with_for_update():
        settings = dict(user.settings or {})
        wangh = dict(settings.get("wangh") or {})
        chats = wangh.get("writing_chats") or {}
        kept = {project: chat for project, chat in chats.items() if chat not in deleted[user.id]}
        if len(kept) != len(chats):
            wangh["writing_chats"] = kept
            settings["wangh"] = wangh
            user.settings = settings


class UsersTable:
    def insert_new_user(
        self,
        id: str,
        name: str,
        email: str,
        profile_image_url: str = "/user.png",
        role: str = "pending",
        username: Optional[str] = None,
        oauth: Optional[dict] = None,
        db: Optional[Session] = None,
    ) -> Optional[UserModel]:
        with get_db_context(db) as db:
            user = UserModel(
                **{
                    "id": id,
                    "email": email,
                    "name": name,
                    "role": role,
                    "profile_image_url": profile_image_url,
                    "last_active_at": int(time.time()),
                    "created_at": int(time.time()),
                    "updated_at": int(time.time()),
                    "username": username,
                    "oauth": oauth,
                }
            )
            result = User(**user.model_dump())
            db.add(result)
            db.commit()
            db.refresh(result)
            if result:
                return user
            else:
                return None

    def get_user_by_id(
        self, id: str, db: Optional[Session] = None
    ) -> Optional[UserModel]:
        try:
            with get_db_context(db) as db:
                user = db.query(User).filter_by(id=id).first()
                return UserModel.model_validate(user)
        except Exception:
            return None

    def get_user_by_api_key(
        self, api_key: str, db: Optional[Session] = None
    ) -> Optional[UserModel]:
        try:
            with get_db_context(db) as db:
                user = (
                    db.query(User)
                    .join(ApiKey, User.id == ApiKey.user_id)
                    .filter(ApiKey.key == api_key)
                    .first()
                )
                return UserModel.model_validate(user) if user else None
        except Exception:
            return None

    def get_user_by_email(
        self, email: str, db: Optional[Session] = None
    ) -> Optional[UserModel]:
        try:
            with get_db_context(db) as db:
                user = (
                    db.query(User)
                    .filter(func.lower(User.email) == email.lower())
                    .first()
                )
                return UserModel.model_validate(user) if user else None
        except Exception:
            return None

    def get_user_by_oauth_sub(
        self, provider: str, sub: str, db: Optional[Session] = None
    ) -> Optional[UserModel]:
        try:
            with get_db_context(db) as db:  # type: Session
                dialect_name = db.bind.dialect.name

                query = db.query(User)
                if dialect_name == "sqlite":
                    query = query.filter(User.oauth.contains({provider: {"sub": sub}}))
                elif dialect_name == "postgresql":
                    query = query.filter(
                        User.oauth[provider].cast(JSONB)["sub"].astext == sub
                    )

                user = query.first()
                return UserModel.model_validate(user) if user else None
        except Exception as e:
            # You may want to log the exception here
            return None

    def get_user_by_scim_external_id(
        self, provider: str, external_id: str, db: Optional[Session] = None
    ) -> Optional[UserModel]:
        try:
            with get_db_context(db) as db:  # type: Session
                dialect_name = db.bind.dialect.name

                query = db.query(User)
                if dialect_name == "sqlite":
                    query = query.filter(
                        User.scim.contains({provider: {"external_id": external_id}})
                    )
                elif dialect_name == "postgresql":
                    query = query.filter(
                        User.scim[provider].cast(JSONB)["external_id"].astext
                        == external_id
                    )

                user = query.first()
                return UserModel.model_validate(user) if user else None
        except Exception:
            return None

    def get_users(
        self,
        filter: Optional[dict] = None,
        skip: Optional[int] = None,
        limit: Optional[int] = None,
        db: Optional[Session] = None,
    ) -> dict:
        with get_db_context(db) as db:
            query = db.query(User).options(defer(User.profile_image_url))

            if filter:
                query_key = filter.get("query")
                if query_key:
                    query = query.filter(
                        or_(
                            User.name.ilike(f"%{query_key}%"),
                            User.email.ilike(f"%{query_key}%"),
                            User.aliases.ilike(f"%{query_key}%"),
                            User.user_tags.ilike(f"%{query_key}%"),
                        )
                    )


                user_ids = filter.get("user_ids")
                group_ids = filter.get("group_ids")

                if isinstance(user_ids, list) and isinstance(group_ids, list):
                    if not user_ids and not group_ids:
                        return {"users": [], "total": 0}

                if user_ids:
                    query = query.filter(User.id.in_(user_ids))

                if group_ids:
                    query = query.filter(
                        exists(
                            permission_group_ids_for_user(User.id)
                            .where(GroupMember.group_id.in_(group_ids))
                            .correlate(User)
                        )
                    )

                subscription_status = filter.get("subscription_status")
                subscription_soon_days = filter.get("subscription_soon_days")
                if subscription_status or subscription_soon_days is not None:
                    from open_webui.models.subscriptions import UserSubscription as SubTable
                    _now = int(time.time())

                    if subscription_status == "active":
                        query = query.filter(
                            exists(
                                select(SubTable.id).where(
                                    SubTable.user_id == User.id,
                                    SubTable.ends_at > _now,
                                )
                            )
                        )
                    elif subscription_status == "expired":
                        query = query.filter(
                            exists(
                                select(SubTable.id).where(
                                    SubTable.user_id == User.id,
                                    SubTable.ends_at <= _now,
                                )
                            )
                        )
                    elif subscription_status == "none":
                        query = query.filter(
                            ~exists(
                                select(SubTable.id).where(
                                    SubTable.user_id == User.id,
                                )
                            )
                        )

                    if subscription_soon_days is not None and subscription_soon_days > 0:
                        soon_ts = _now + int(subscription_soon_days) * 86400
                        query = query.filter(
                            exists(
                                select(SubTable.id).where(
                                    SubTable.user_id == User.id,
                                    SubTable.ends_at > _now,
                                    SubTable.ends_at <= soon_ts,
                                )
                            )
                        )

                roles = filter.get("roles")
                if roles:
                    include_roles = [role for role in roles if not role.startswith("!")]
                    exclude_roles = [role[1:] for role in roles if role.startswith("!")]

                    if include_roles:
                        query = query.filter(User.role.in_(include_roles))
                    if exclude_roles:
                        query = query.filter(~User.role.in_(exclude_roles))

                order_by = filter.get("order_by")
                direction = filter.get("direction")

                if order_by and order_by.startswith("group_id:"):
                    group_id = order_by.split(":", 1)[1]

                    membership_exists = exists(
                        permission_group_ids_for_user(User.id)
                        .where(GroupMember.group_id == group_id)
                        .correlate(User)
                    )

                    group_sort = case((membership_exists, 1), else_=0)

                    if direction == "asc":
                        query = query.order_by(group_sort.asc(), User.name.asc())
                    else:
                        query = query.order_by(group_sort.desc(), User.name.asc())

                elif order_by == "name":
                    if direction == "asc":
                        query = query.order_by(User.name.asc(), User.id.asc())
                    else:
                        query = query.order_by(User.name.desc(), User.id.asc())

                elif order_by == "email":
                    if direction == "asc":
                        query = query.order_by(User.email.asc())
                    else:
                        query = query.order_by(User.email.desc())

                elif order_by == "created_at":
                    if direction == "asc":
                        query = query.order_by(User.created_at.asc())
                    else:
                        query = query.order_by(User.created_at.desc())

                elif order_by == "last_active_at":
                    if direction == "asc":
                        query = query.order_by(User.last_active_at.asc())
                    else:
                        query = query.order_by(User.last_active_at.desc())

                elif order_by == "updated_at":
                    if direction == "asc":
                        query = query.order_by(User.updated_at.asc())
                    else:
                        query = query.order_by(User.updated_at.desc())
                elif order_by == "role":
                    if direction == "asc":
                        query = query.order_by(User.role.asc())
                    else:
                        query = query.order_by(User.role.desc())

                elif order_by == "user_tags":
                    tag_val = func.coalesce(User.user_tags, "")
                    if direction == "asc":
                        query = query.order_by(tag_val.asc(), User.name.asc())
                    else:
                        query = query.order_by(tag_val.desc(), User.name.asc())

                elif order_by == "aliases":
                    alias_val = func.coalesce(User.aliases, "")
                    if direction == "asc":
                        query = query.order_by(alias_val.asc(), User.name.asc())
                    else:
                        query = query.order_by(alias_val.desc(), User.name.asc())

                elif order_by == "credit":
                    credit_subq = (
                        select(Credit.user_id.label("user_id"), Credit.credit.label("credit"))
                        .subquery()
                    )
                    credit_value = func.coalesce(credit_subq.c.credit, 0)
                    query = query.outerjoin(
                        credit_subq, credit_subq.c.user_id == User.id
                    )
                    if direction == "asc":
                        query = query.order_by(credit_value.asc(), User.name.asc())
                    else:
                        query = query.order_by(credit_value.desc(), User.name.asc())

                elif order_by == "subscription_ends_at":
                    from open_webui.models.subscriptions import UserSubscription as SubTable
                    sub_subq = (
                        select(
                            SubTable.user_id.label("user_id"),
                            SubTable.ends_at.label("ends_at"),
                        )
                        .subquery()
                    )
                    ends_at = sub_subq.c.ends_at
                    nulls_last = case((ends_at.is_(None), 1), else_=0)
                    query = query.outerjoin(sub_subq, sub_subq.c.user_id == User.id)
                    if direction == "asc":
                        query = query.order_by(nulls_last.asc(), ends_at.asc(), User.name.asc())
                    else:
                        query = query.order_by(nulls_last.asc(), ends_at.desc(), User.name.asc())

                elif order_by == "subscription_status":
                    from open_webui.models.subscriptions import UserSubscription as SubTable
                    _now = int(time.time())
                    sub_subq = (
                        select(
                            SubTable.user_id.label("user_id"),
                            SubTable.starts_at.label("starts_at"),
                            SubTable.ends_at.label("ends_at"),
                        )
                        .subquery()
                    )
                    starts_at = sub_subq.c.starts_at
                    ends_at = sub_subq.c.ends_at
                    query = query.outerjoin(sub_subq, sub_subq.c.user_id == User.id)
                    status_rank = case(
                        (starts_at.is_(None), 0),
                        (ends_at <= _now, 1),
                        else_=2,
                    )
                    if direction == "asc":
                        query = query.order_by(status_rank.asc(), User.name.asc())
                    else:
                        query = query.order_by(status_rank.desc(), User.name.asc())

            else:
                query = query.order_by(User.created_at.desc())

            total = query.count()

            if skip is not None:
                query = query.offset(skip)
            if limit is not None:
                query = query.limit(limit)

            users = query.all()
            return {
                "users": [UserModel.model_validate(user) for user in users],
                "total": total,
            }

    def get_users_by_group_id(
        self, group_id: str, db: Optional[Session] = None
    ) -> list[UserModel]:
        with get_db_context(db) as db:
            users = (
                db.query(User)
                .options(defer(User.profile_image_url))
                .join(GroupMember, User.id == GroupMember.user_id)
                .join(Group, Group.id == GroupMember.group_id)
                .filter(Group.id == group_id, permission_group_condition())
                .all()
            )
            return [UserModel.model_validate(user) for user in users]

    def get_users_by_user_ids(
        self, user_ids: list[str], db: Optional[Session] = None
    ) -> list[UserStatusModel]:
        with get_db_context(db) as db:
            users = (
                db.query(User)
                .options(defer(User.profile_image_url))
                .filter(User.id.in_(user_ids))
                .all()
            )
            return [UserModel.model_validate(user) for user in users]

    def get_num_users(self, db: Optional[Session] = None) -> Optional[int]:
        with get_db_context(db) as db:
            return db.query(User).count()

    def has_users(self, db: Optional[Session] = None) -> bool:
        with get_db_context(db) as db:
            return db.query(db.query(User).exists()).scalar()

    def get_first_user(self, db: Optional[Session] = None) -> UserModel:
        try:
            with get_db_context(db) as db:
                user = db.query(User).order_by(User.created_at).first()
                return UserModel.model_validate(user)
        except Exception:
            return None

    def get_user_webhook_url_by_id(
        self, id: str, db: Optional[Session] = None
    ) -> Optional[str]:
        try:
            with get_db_context(db) as db:
                user = db.query(User).filter_by(id=id).first()

                if user.settings is None:
                    return None
                else:
                    return (
                        user.settings.get("ui", {})
                        .get("notifications", {})
                        .get("webhook_url", None)
                    )
        except Exception:
            return None

    def get_num_users_active_today(self, db: Optional[Session] = None) -> Optional[int]:
        with get_db_context(db) as db:
            current_timestamp = int(datetime.datetime.now().timestamp())
            today_midnight_timestamp = current_timestamp - (current_timestamp % 86400)
            query = db.query(User).filter(
                User.last_active_at > today_midnight_timestamp
            )
            return query.count()

    def update_user_role_by_id(
        self, id: str, role: str, db: Optional[Session] = None
    ) -> Optional[UserModel]:
        try:
            with get_db_context(db) as db:
                user = db.query(User).filter_by(id=id).first()
                if not user:
                    return None
                user.role = role
                db.commit()
                db.refresh(user)
                return UserModel.model_validate(user)
        except Exception:
            return None

    def update_user_status_by_id(
        self, id: str, form_data: UserStatus, db: Optional[Session] = None
    ) -> Optional[UserModel]:
        try:
            with get_db_context(db) as db:
                user = db.query(User).filter_by(id=id).first()
                if not user:
                    return None
                for key, value in form_data.model_dump(exclude_none=True).items():
                    setattr(user, key, value)
                db.commit()
                db.refresh(user)
                return UserModel.model_validate(user)
        except Exception:
            return None

    def update_user_profile_image_url_by_id(
        self, id: str, profile_image_url: str, db: Optional[Session] = None
    ) -> Optional[UserModel]:
        try:
            with get_db_context(db) as db:
                user = db.query(User).filter_by(id=id).first()
                if not user:
                    return None
                user.profile_image_url = profile_image_url
                db.commit()
                db.refresh(user)
                return UserModel.model_validate(user)
        except Exception:
            return None

    @throttle(DATABASE_USER_ACTIVE_STATUS_UPDATE_INTERVAL)
    def update_last_active_by_id(
        self, id: str, db: Optional[Session] = None
    ) -> Optional[UserModel]:
        try:
            with get_db_context(db) as db:
                user = db.query(User).filter_by(id=id).first()
                if not user:
                    return None
                user.last_active_at = int(time.time())
                db.commit()
                db.refresh(user)
                return UserModel.model_validate(user)
        except Exception:
            return None

    def update_user_oauth_by_id(
        self, id: str, provider: str, sub: str, db: Optional[Session] = None
    ) -> Optional[UserModel]:
        """
        Update or insert an OAuth provider/sub pair into the user's oauth JSON field.
        Example resulting structure:
            {
                "google": { "sub": "123" },
                "github": { "sub": "abc" }
            }
        """
        try:
            with get_db_context(db) as db:
                user = db.query(User).filter_by(id=id).first()
                if not user:
                    return None

                # Load existing oauth JSON or create empty
                oauth = user.oauth or {}

                # Update or insert provider entry
                oauth[provider] = {"sub": sub}

                # Persist updated JSON
                db.query(User).filter_by(id=id).update({"oauth": oauth})
                db.commit()

                return UserModel.model_validate(user)

        except Exception:
            return None

    def update_user_scim_by_id(
        self,
        id: str,
        provider: str,
        external_id: str,
        db: Optional[Session] = None,
    ) -> Optional[UserModel]:
        """
        Update or insert a SCIM provider/external_id pair into the user's scim JSON field.
        Example resulting structure:
            {
                "microsoft": { "external_id": "abc" },
                "okta": { "external_id": "def" }
            }
        """
        try:
            with get_db_context(db) as db:
                user = db.query(User).filter_by(id=id).first()
                if not user:
                    return None

                scim = user.scim or {}
                scim[provider] = {"external_id": external_id}

                db.query(User).filter_by(id=id).update({"scim": scim})
                db.commit()

                return UserModel.model_validate(user)

        except Exception:
            return None

    def update_user_by_id(
        self, id: str, updated: dict, db: Optional[Session] = None
    ) -> Optional[UserModel]:
        try:
            with get_db_context(db) as db:
                user = db.query(User).filter_by(id=id).first()
                if not user:
                    return None
                for key, value in updated.items():
                    setattr(user, key, value)
                db.commit()
                db.refresh(user)
                return UserModel.model_validate(user)
        except Exception as e:
            print(e)
            return None

    def update_user_settings_by_id(
        self, id: str, updated: dict, db: Optional[Session] = None
    ) -> Optional[UserModel]:
        try:
            with get_db_context(db) as db:
                user = db.query(User).filter_by(id=id).first()
                if not user:
                    return None

                user_settings = user.settings

                if user_settings is None:
                    user_settings = {}

                user_settings.update(updated)
                user_settings = UserSettings.model_validate(user_settings).model_dump(exclude_unset=True)

                db.query(User).filter_by(id=id).update({"settings": user_settings})
                db.commit()

                user = db.query(User).filter_by(id=id).first()
                return UserModel.model_validate(user)
        except Exception:
            return None

    def initialize_model_preferences_by_id(
        self, id: str, model_ids: list[str], pinned_model_ids: list[str],
        db: Optional[Session] = None,
    ) -> Optional[UserModel]:
        """Apply new defaults once while preserving every user-customized pair."""
        with get_db_context(db) as db:
            _begin_sqlite_write(db)
            user = db.query(User).filter_by(id=id).with_for_update().first()
            if user is None:
                return None
            settings = dict(user.settings or {})
            ui = dict(settings.get("ui") or {})
            if ui.get("modelPreferencesVersion") != MODEL_PREFERENCES_VERSION:
                if _model_preference_pair(ui) in LEGACY_DEFAULT_MODEL_PREFERENCES:
                    ui["models"] = model_ids[:1]
                    ui["pinnedModels"] = pinned_model_ids
                else:
                    ui.setdefault("models", model_ids[:1])
                    ui.setdefault("pinnedModels", pinned_model_ids)
                ui.setdefault("modelOrder", [])
                ui["modelPreferencesVersion"] = MODEL_PREFERENCES_VERSION
                settings["ui"] = ui
                user.settings = settings
                db.commit()
                db.refresh(user)
            return UserModel.model_validate(user)

    def update_wangh_image_resolution_by_id(
        self, id: str, resolution: str, db: Optional[Session] = None,
    ) -> Optional[UserModel]:
        """Save image clarity under the user row lock, preserving other preferences."""
        if resolution not in {"1K", "2K", "4K"}:
            raise ValueError("Unsupported image resolution")
        with get_db_context(db) as db:
            _begin_sqlite_write(db)
            user = db.query(User).filter_by(id=id).with_for_update().first()
            if user is None:
                return None
            settings = dict(user.settings or {})
            wangh = dict(settings.get("wangh") or {})
            if wangh.get("image_resolution") != resolution:
                wangh["image_resolution"] = resolution
                settings["wangh"] = wangh
                user.settings = settings
                user.updated_at = int(time.time())
                db.commit()
                db.refresh(user)
            return UserModel.model_validate(user)

    def set_wangh_writing_chat_by_id(
        self, id: str, project_id: str, chat_id: str, expected: Optional[str], db: Optional[Session] = None,
    ) -> Optional[str]:
        """Link a writing project to its conversation unless another request linked one first."""
        with get_db_context(db) as db:
            _begin_sqlite_write(db)
            user = db.query(User).filter_by(id=id).with_for_update().first()
            if user is None:
                return None
            settings = dict(user.settings or {})
            wangh = dict(settings.get("wangh") or {})
            chats = dict(wangh.get("writing_chats") or {})
            if chats.get(project_id) != expected:
                db.rollback()
                return chats.get(project_id)
            chats[project_id] = chat_id
            wangh["writing_chats"] = chats
            settings["wangh"] = wangh
            user.settings = settings
            user.updated_at = int(time.time())
            db.commit()
            return chat_id

    def update_wangh_subagent_model_by_id(
        self,
        id: str,
        model: Optional[str],
        reasoning_effort: Optional[str],
        db: Optional[Session] = None,
    ) -> Optional[UserModel]:
        """Save the account's default child model and thinking level under the row lock.

        ``model=None`` clears the preference so the run uses its default route.
        Callers validate the values against the supported child choices.
        """
        with get_db_context(db) as db:
            _begin_sqlite_write(db)
            user = db.query(User).filter_by(id=id).with_for_update().first()
            if user is None:
                return None
            settings = dict(user.settings) if isinstance(user.settings, dict) else {}
            wangh = dict(settings.get("wangh") or {}) if isinstance(settings.get("wangh"), dict) else {}
            value = (
                {"model": model, **({"reasoning_effort": reasoning_effort} if reasoning_effort else {})}
                if model
                else None
            )
            if wangh.get("subagent_model") != value:
                if value is None:
                    wangh.pop("subagent_model", None)
                else:
                    wangh["subagent_model"] = value
                settings["wangh"] = wangh
                user.settings = settings
                user.updated_at = int(time.time())
                db.commit()
                db.refresh(user)
            return UserModel.model_validate(user)

    def update_wangh_image_tool_by_id(
        self,
        id: str,
        model: Optional[str],
        resolution: str,
        db: Optional[Session] = None,
    ) -> Optional[UserModel]:
        """Save the agent image tool's model and default resolution under the row lock.

        ``model=None`` selects the automatic default. The saved value replaces
        the earlier ``ui.imageToolModel`` key; callers validate both values.
        """
        with get_db_context(db) as db:
            _begin_sqlite_write(db)
            user = db.query(User).filter_by(id=id).with_for_update().first()
            if user is None:
                return None
            settings = dict(user.settings) if isinstance(user.settings, dict) else {}
            wangh = dict(settings.get("wangh") or {}) if isinstance(settings.get("wangh"), dict) else {}
            ui = dict(settings.get("ui") or {}) if isinstance(settings.get("ui"), dict) else {}
            value = {**({"model": model} if model else {}), "resolution": resolution}
            if wangh.get("image_tool") != value or "imageToolModel" in ui:
                wangh["image_tool"] = value
                settings["wangh"] = wangh
                if "imageToolModel" in ui:
                    ui.pop("imageToolModel")
                    settings["ui"] = ui
                user.settings = settings
                user.updated_at = int(time.time())
                db.commit()
                db.refresh(user)
            return UserModel.model_validate(user)

    def update_wangh_reasoning_effort_by_id(
        self,
        id: str,
        model_id: str,
        effort: Optional[str],
        db: Optional[Session] = None,
    ) -> Optional[UserModel]:
        """Atomically update one model's WangH reasoning preference.

        The regular settings helper replaces a complete top-level value.  A
        reasoning selection is a single entry inside a shared per-user map, so
        its read and write must hold the user row lock or concurrent browser
        tabs can erase each other's model selections.
        """

        with get_db_context(db) as db:
            _begin_sqlite_write(db)
            user = (
                db.query(User)
                .filter(User.id == id)
                .with_for_update()
                .first()
            )
            if user is None:
                return None

            settings = dict(user.settings) if isinstance(user.settings, dict) else {}
            existing_wangh = settings.get("wangh")
            wangh = dict(existing_wangh) if isinstance(existing_wangh, dict) else {}
            existing_preferences = wangh.get("reasoning_efforts")
            preferences = (
                dict(existing_preferences)
                if isinstance(existing_preferences, dict)
                else {}
            )
            normalized_model = str(model_id).strip()
            normalized_effort = str(effort or "").strip()
            if not normalized_model:
                return UserModel.model_validate(user)
            previous_preferences = dict(preferences)
            if normalized_effort:
                preferences[normalized_model] = normalized_effort
            else:
                preferences.pop(normalized_model, None)
            if preferences == previous_preferences:
                return UserModel.model_validate(user)
            wangh["reasoning_efforts"] = preferences
            settings["wangh"] = wangh
            user.settings = settings
            user.updated_at = int(time.time())
            db.commit()
            db.refresh(user)
            return UserModel.model_validate(user)

    def update_wangh_agent_modes_by_id(
        self,
        id: str,
        mutate: Callable[[dict], dict],
        db: Optional[Session] = None,
    ) -> Optional[dict]:
        """Atomically mutate one user's WangH custom-mode document."""

        with get_db_context(db) as db:
            _begin_sqlite_write(db)
            user = db.query(User).filter(User.id == id).with_for_update().first()
            if user is None:
                return None

            settings = dict(user.settings) if isinstance(user.settings, dict) else {}
            raw_wangh = settings.get("wangh")
            wangh = dict(raw_wangh) if isinstance(raw_wangh, dict) else {}
            raw_modes = wangh.get("agent_modes")
            modes = copy.deepcopy(raw_modes) if isinstance(raw_modes, dict) else {}
            updated = mutate(modes)
            if not isinstance(updated, dict):
                raise ValueError("WangH agent modes must be an object")

            wangh["agent_modes"] = updated
            settings["wangh"] = wangh
            user.settings = settings
            user.updated_at = int(time.time())
            db.commit()
            return copy.deepcopy(updated)

    def delete_user_by_id(self, id: str, db: Optional[Session] = None) -> bool:
        try:
            # Remove User from Groups
            Groups.remove_user_from_all_groups(id)

            # Delete User Chats
            result = Chats.delete_chats_by_user_id(id, db=db)
            if result:
                # Agent rows are intentionally user-scoped but do not all carry
                # a User foreign key, so database cascades cannot remove them.
                from open_webui.models.agents import Agents
                from open_webui.models.storage import StorageLedger

                Agents.delete_user_data(id, db=db)
                StorageLedger.delete_user_data(id, db=db)
                with get_db_context(db) as db:
                    from open_webui.models.cleanup import enqueue_cleanup, remove_unreferenced_files
                    remove_unreferenced_files(db, user_id=id)
                    from open_webui.models.user_memory import delete_memories_for_user  # user-memory hook

                    delete_memories_for_user(db, id)  # user-memory hook
                    # Delete User
                    db.query(User).filter_by(id=id).delete()
                    enqueue_cleanup(db, "user", {"user_id": id})
                    db.commit()

                return True
            else:
                return False
        except Exception:
            return False

    def get_user_api_key_by_id(
        self, id: str, db: Optional[Session] = None
    ) -> Optional[str]:
        try:
            with get_db_context(db) as db:
                api_key = db.query(ApiKey).filter_by(user_id=id).first()
                return api_key.key if api_key else None
        except Exception:
            return None

    def update_user_api_key_by_id(
        self, id: str, api_key: str, db: Optional[Session] = None
    ) -> bool:
        try:
            with get_db_context(db) as db:
                db.query(ApiKey).filter_by(user_id=id).delete()
                db.commit()

                now = int(time.time())
                new_api_key = ApiKey(
                    id=f"key_{id}",
                    user_id=id,
                    key=api_key,
                    created_at=now,
                    updated_at=now,
                )
                db.add(new_api_key)
                db.commit()

                return True

        except Exception:
            return False

    def delete_user_api_key_by_id(self, id: str, db: Optional[Session] = None) -> bool:
        try:
            with get_db_context(db) as db:
                db.query(ApiKey).filter_by(user_id=id).delete()
                db.commit()
                return True
        except Exception:
            return False

    def get_valid_user_ids(
        self, user_ids: list[str], db: Optional[Session] = None
    ) -> list[str]:
        with get_db_context(db) as db:
            users = db.query(User).filter(User.id.in_(user_ids)).all()
            return [user.id for user in users]

    def get_super_admin_user(self, db: Optional[Session] = None) -> Optional[UserModel]:
        with get_db_context(db) as db:
            user = db.query(User).filter_by(role="admin").first()
            if user:
                return UserModel.model_validate(user)
            else:
                return None

    def get_active_user_count(self, db: Optional[Session] = None) -> int:
        with get_db_context(db) as db:
            # Consider user active if last_active_at within the last 3 minutes
            three_minutes_ago = int(time.time()) - 180
            count = (
                db.query(User).filter(User.last_active_at >= three_minutes_ago).count()
            )
            return count

    @staticmethod
    def is_active(user: UserModel) -> bool:
        """Compute active status from an already-loaded UserModel (no DB hit)."""
        if user.last_active_at:
            three_minutes_ago = int(time.time()) - 180
            return user.last_active_at >= three_minutes_ago
        return False

    def is_user_active(self, user_id: str, db: Optional[Session] = None) -> bool:
        with get_db_context(db) as db:
            user = db.query(User).filter_by(id=user_id).first()
            if user and user.last_active_at:
                # Consider user active if last_active_at within the last 3 minutes
                three_minutes_ago = int(time.time()) - 180
                return user.last_active_at >= three_minutes_ago
            return False


Users = UsersTable()
