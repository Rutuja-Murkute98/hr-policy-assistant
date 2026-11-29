"""Organisations, users, API keys, sign-in tokens and the audit log.

Finding which organisation a login or key belongs to has to look across tenants, so those few lookups
run as the database owner. Everything an organisation does after that runs inside its own tenant.
"""
import base64
import hashlib
import json
import logging
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import httpx
import jwt
from sqlalchemy import Engine, text

from app import config
from app.config import Tenant
from app.organisation.tenancy import TenantEngine, check_tenant_id
from app.safety.pii import mask, mask_value

if TYPE_CHECKING:
    from app.auth.passwords import PasswordAccounts

logger = logging.getLogger("hr_helpdesk")

Role = Literal["employee", "admin", "platform_admin"]
ROLES = ("employee", "admin", "platform_admin")
KEY_PREFIX = "hrk_"
JWKS_TIMEOUT_SECONDS = 10


@dataclass
class Principal:
    """Who is making this request. The tenant always comes from here, never from what the caller sends."""

    tenant_id: str
    user_id: str | None
    role: Role
    source: Literal["oidc", "password", "api_key", "demo_key"]
    email: str = ""
    name: str = ""
    account_id: str = ""  # the users row, for a signed-in person. user_id can be their employee id instead


class IdentityError(Exception):
    """Sign-in failed. The message is safe to show, and doesn't say which check failed."""


class OrganisationUnavailable(Exception):
    """The organisation doesn't exist or is suspended."""


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class AuditLog:
    """Record who did what. Requests can only add to it: the app's database role can't change or delete entries."""

    def __init__(self, engine: Engine):
        self.engine = engine

    def record(self, tenant_id: str, actor: str, action: str, target: str = "", details: dict | None = None) -> None:
        """Add an entry. The actor is an id, kept as it is: an audit log has to say who did it."""
        with self.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO audit_events (tenant_id, actor, action, target, details) "
                "VALUES (:tenant_id, :actor, :action, :target, CAST(:details AS jsonb))"
            ), {"tenant_id": tenant_id, "actor": actor, "action": action, "target": mask(target),
                "details": json.dumps(mask_value(details or {}), default=str)})

    def purge_metrics_older_than(self, days: int) -> int:
        with self.engine.begin() as connection:
            return connection.execute(text(
                "DELETE FROM answer_metrics WHERE created_at < now() - make_interval(days => :days)"
            ), {"days": days}).rowcount

    def purge_older_than(self, days: int) -> int:
        """Remove entries past the retention period, at startup, so personal data isn't kept for ever."""
        removed = 0
        with self.engine.begin() as connection:
            for table in ("audit_events", "tool_audit_log"):
                removed += connection.execute(text(
                    f"DELETE FROM {table} WHERE created_at < now() - make_interval(days => :days)"
                ), {"days": days}).rowcount
        return removed

    def recent(self, tenant_id: str, limit: int = 100) -> list[dict]:
        with TenantEngine(self.engine, tenant_id).begin() as connection:
            rows = connection.execute(text(
                "SELECT actor, action, target, details, created_at FROM audit_events "
                "WHERE tenant_id = :tenant_id ORDER BY id DESC LIMIT :limit"
            ), {"tenant_id": tenant_id, "limit": limit}).all()
        return [{"actor": row.actor, "action": row.action, "target": row.target, "details": row.details,
                 "created_at": row.created_at.isoformat()} for row in rows]


class Organisations:
    def __init__(self, engine: Engine):
        self.engine = engine

    def ensure(self, profile: Tenant) -> None:
        """Add the organisation from a tenant file. An existing one is left as it is."""
        with self.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO organisations (id, company_name, legal_name, contact_email, product_name, logo_initials, "
                "default_category, document_categories, domain) VALUES (:id, :company_name, :legal_name, "
                ":contact_email, :product_name, :logo_initials, :default_category, "
                "CAST(:document_categories AS jsonb), :domain) "
                "ON CONFLICT (id) DO NOTHING"
            ), {**profile.model_dump(), "document_categories": json.dumps(profile.document_categories)})

    def get(self, tenant_id: str) -> Tenant | None:
        with self.engine.connect() as connection:
            row = connection.execute(text(
                "SELECT * FROM organisations WHERE id = :id AND active"
            ), {"id": tenant_id}).first()
        if not row:
            return None
        return Tenant(id=row.id, company_name=row.company_name, legal_name=row.legal_name,
                      contact_email=row.contact_email, product_name=row.product_name, logo_initials=row.logo_initials,
                      default_category=row.default_category, document_categories=row.document_categories,
                      domain=row.domain)

    def list_all(self) -> list[dict]:
        with self.engine.connect() as connection:
            rows = connection.execute(text(
                "SELECT id, company_name, domain, active, created_at FROM organisations ORDER BY id"
            )).all()
        return [{"id": row.id, "company_name": row.company_name, "domain": row.domain, "active": row.active,
                 "created_at": row.created_at.isoformat()} for row in rows]

    def active_ids(self) -> list[str]:
        with self.engine.connect() as connection:
            return [row.id for row in connection.execute(text("SELECT id FROM organisations WHERE active")).all()]

    def create(self, profile: Tenant) -> None:
        check_tenant_id(profile.id)
        with self.engine.connect() as connection:
            if connection.execute(text("SELECT 1 FROM organisations WHERE id = :id"), {"id": profile.id}).first():
                raise ValueError("That organisation already exists")
        self.ensure(profile)

    def set_active(self, tenant_id: str, active: bool) -> bool:
        """Suspend or restore an organisation. Suspending stops its logins and API keys straight away."""
        with self.engine.begin() as connection:
            return connection.execute(text("UPDATE organisations SET active = :active WHERE id = :id"),
                                      {"id": tenant_id, "active": active}).rowcount > 0


class Users:
    def __init__(self, engine: Engine):
        self.engine = engine

    def find_by_email(self, email: str):
        with self.engine.connect() as connection:
            return connection.execute(text(
                "SELECT u.*, o.active AS organisation_active FROM users u JOIN organisations o ON o.id = u.tenant_id "
                "WHERE lower(u.email) = lower(:email)"
            ), {"email": email}).first()

    def pin_subject(self, user_id: str, subject: str) -> None:
        with self.engine.begin() as connection:
            connection.execute(text("UPDATE users SET oidc_subject = :subject WHERE id = :id"),
                               {"id": user_id, "subject": subject})

    def create(self, tenant_id: str, email: str, role: str, employee_id: str | None = None,
               display_name: str = "") -> dict:
        if role not in ROLES:
            raise ValueError(f"Role must be one of: {', '.join(ROLES)}")
        if self.find_by_email(email):
            raise ValueError("That email is already registered")
        self._check_employee_free(tenant_id, employee_id)
        user_id = uuid.uuid4().hex
        with self.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO users (id, tenant_id, email, employee_id, display_name, role) "
                "VALUES (:id, :tenant_id, :email, :employee_id, :display_name, :role)"
            ), {"id": user_id, "tenant_id": tenant_id, "email": email, "employee_id": employee_id,
                "display_name": display_name, "role": role})
        return {"id": user_id, "email": email, "role": role, "employee_id": employee_id}

    def _check_employee_free(self, tenant_id: str, employee_id: str | None, user_id: str = "") -> None:
        """Two accounts on one employee record could each read and act on the other's records."""
        if not employee_id:
            return
        with TenantEngine(self.engine, tenant_id).begin() as connection:
            taken = connection.execute(text(
                "SELECT 1 FROM users WHERE tenant_id = :tenant_id AND employee_id = :employee_id AND id <> :id"
            ), {"tenant_id": tenant_id, "employee_id": employee_id, "id": user_id}).first()
        if taken:
            raise ValueError("That employee ID already belongs to another person")

    def list_for_tenant(self, tenant_id: str) -> list[dict]:
        with TenantEngine(self.engine, tenant_id).begin() as connection:
            rows = connection.execute(text(
                "SELECT id, email, employee_id, display_name, role, active FROM users "
                "WHERE tenant_id = :tenant_id ORDER BY email"
            ), {"tenant_id": tenant_id}).all()
        return [{"id": row.id, "email": row.email, "employee_id": row.employee_id,
                 "display_name": row.display_name, "role": row.role, "active": row.active} for row in rows]

    def update(self, tenant_id: str, user_id: str, role: str | None, active: bool | None,
               employee_id: str | None = None) -> bool:
        if role is not None and role not in ("employee", "admin"):
            raise ValueError("Role must be employee or admin")
        self._check_employee_free(tenant_id, employee_id, user_id)
        with TenantEngine(self.engine, tenant_id).begin() as connection:
            result = connection.execute(text(
                "UPDATE users SET role = COALESCE(:role, role), active = COALESCE(:active, active), "
                "employee_id = COALESCE(:employee_id, employee_id) "
                "WHERE id = :id AND tenant_id = :tenant_id AND role <> 'platform_admin'"
            ), {"id": user_id, "tenant_id": tenant_id, "role": role, "active": active, "employee_id": employee_id})
        return result.rowcount > 0


PHOTO_TYPES = {b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg"}
MAX_PHOTO_BYTES = 300_000


def photo_type(data: bytes) -> str | None:
    """Recognise a photo by its first bytes, not its name. Anything else, such as SVG, can hold a script."""
    for signature, content_type in PHOTO_TYPES.items():
        if data.startswith(signature):
            return content_type
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


class Profiles:
    """A signed-in person's own name, job details and photo. Each person can only reach their own."""

    def __init__(self, engine: Engine):
        self.engine = engine

    def get(self, tenant_id: str, account_id: str) -> dict:
        with TenantEngine(self.engine, tenant_id).begin() as connection:
            row = connection.execute(text(
                "SELECT u.display_name, u.email, p.job_title, p.department, p.location, p.photo, p.photo_type "
                "FROM users u LEFT JOIN user_profiles p ON p.user_id = u.id "
                "WHERE u.id = :id AND u.tenant_id = :tenant_id"
            ), {"id": account_id, "tenant_id": tenant_id}).first()
        if row is None:
            return {}
        photo = f"data:{row.photo_type};base64,{base64.b64encode(row.photo).decode()}" if row.photo else ""
        return {"display_name": row.display_name, "email": row.email, "job_title": row.job_title or "",
                "department": row.department or "", "location": row.location or "", "photo": photo}

    def _ensure(self, connection, tenant_id: str, account_id: str) -> None:
        connection.execute(text(
            "INSERT INTO user_profiles (user_id, tenant_id) VALUES (:id, :tenant_id) ON CONFLICT (user_id) DO NOTHING"
        ), {"id": account_id, "tenant_id": tenant_id})

    def update(self, tenant_id: str, account_id: str, display_name: str, job_title: str, department: str,
               location: str) -> None:
        with TenantEngine(self.engine, tenant_id).begin() as connection:
            connection.execute(text(
                "UPDATE users SET display_name = :name WHERE id = :id AND tenant_id = :tenant_id"
            ), {"name": display_name, "id": account_id, "tenant_id": tenant_id})
            self._ensure(connection, tenant_id, account_id)
            connection.execute(text(
                "UPDATE user_profiles SET job_title = :job_title, department = :department, location = :location, "
                "updated_at = now() WHERE user_id = :id AND tenant_id = :tenant_id"
            ), {"job_title": job_title, "department": department, "location": location, "id": account_id,
                "tenant_id": tenant_id})

    def set_photo(self, tenant_id: str, account_id: str, data: bytes | None, content_type: str | None) -> None:
        with TenantEngine(self.engine, tenant_id).begin() as connection:
            self._ensure(connection, tenant_id, account_id)
            connection.execute(text(
                "UPDATE user_profiles SET photo = :photo, photo_type = :type, updated_at = now() "
                "WHERE user_id = :id AND tenant_id = :tenant_id"
            ), {"photo": data, "type": content_type, "id": account_id, "tenant_id": tenant_id})


class ApiKeys:
    """Keys for integrations, one or more per organisation. Only a hash is stored."""

    def __init__(self, engine: Engine):
        self.engine = engine

    def create(self, tenant_id: str, name: str, created_by: str) -> dict:
        key = KEY_PREFIX + secrets.token_urlsafe(32)
        key_id = uuid.uuid4().hex
        with TenantEngine(self.engine, tenant_id).begin() as connection:
            connection.execute(text(
                "INSERT INTO api_keys (id, tenant_id, name, key_hash, key_prefix, created_by) "
                "VALUES (:id, :tenant_id, :name, :hash, :prefix, :created_by)"
            ), {"id": key_id, "tenant_id": tenant_id, "name": name, "hash": hash_key(key), "prefix": key[:10],
                "created_by": created_by})
        return {"id": key_id, "name": name, "key": key}  # the only time the key is ever shown

    def tenant_for(self, key: str) -> str | None:
        with self.engine.begin() as connection:
            row = connection.execute(text(
                "UPDATE api_keys k SET last_used_at = now() FROM organisations o WHERE k.key_hash = :hash "
                "AND k.revoked_at IS NULL AND o.id = k.tenant_id AND o.active RETURNING k.tenant_id"
            ), {"hash": hash_key(key)}).first()
        return row.tenant_id if row else None

    def list_for_tenant(self, tenant_id: str) -> list[dict]:
        with TenantEngine(self.engine, tenant_id).begin() as connection:
            rows = connection.execute(text(
                "SELECT id, name, key_prefix, created_by, created_at, last_used_at, revoked_at FROM api_keys "
                "WHERE tenant_id = :tenant_id ORDER BY created_at DESC"
            ), {"tenant_id": tenant_id}).all()
        return [{"id": row.id, "name": row.name, "key_prefix": row.key_prefix, "created_by": row.created_by,
                 "created_at": row.created_at.isoformat(),
                 "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None,
                 "revoked": row.revoked_at is not None} for row in rows]

    def revoke(self, tenant_id: str, key_id: str) -> bool:
        with TenantEngine(self.engine, tenant_id).begin() as connection:
            result = connection.execute(text(
                "UPDATE api_keys SET revoked_at = now() WHERE id = :id AND tenant_id = :tenant_id "
                "AND revoked_at IS NULL"
            ), {"id": key_id, "tenant_id": tenant_id})
        return result.rowcount > 0


def discover_signing_key_getter(issuer: str) -> Callable[[str], object]:
    """Find the provider's published signing keys, from its standard discovery document."""
    url = f"{issuer.rstrip('/')}/.well-known/openid-configuration"
    jwks_uri = httpx.get(url, timeout=JWKS_TIMEOUT_SECONDS).raise_for_status().json()["jwks_uri"]
    client = jwt.PyJWKClient(jwks_uri, cache_keys=True, timeout=JWKS_TIMEOUT_SECONDS)
    return lambda token: client.get_signing_key_from_jwt(token).key


class TokenVerifier:
    """Check a sign-in token's signature, issuer, audience and expiry, then find its user."""

    def __init__(self, issuer: str, audience: str, users: Users, key_getter: Callable[[str], object] | None = None):
        self.issuer = issuer
        self.audience = audience
        self.users = users
        self._key_getter = key_getter

    def _signing_key(self, token: str):
        if self._key_getter is None:
            self._key_getter = discover_signing_key_getter(self.issuer)
        return self._key_getter(token)

    def verify(self, token: str) -> Principal:
        try:
            claims = jwt.decode(token, self._signing_key(token), algorithms=["RS256", "ES256"], audience=self.audience,
                                issuer=self.issuer, options={"require": ["exp", "iat", "sub", "aud", "iss"]})
        except Exception as error:  # a bad token, or the provider's keys can't be reached
            logger.warning("A sign-in token was refused: %s", type(error).__name__)
            raise IdentityError("Please sign in again.") from None
        email = claims.get("email")
        # Required, not assumed: the first sign-in fixes who an email belongs to, so it has to be proven
        if not email or str(claims.get("email_verified")).lower() != "true":
            raise IdentityError("Your sign-in provider didn't confirm your email address.")
        user = self.users.find_by_email(email)
        if not user or not user.active or not user.organisation_active:
            raise IdentityError("This account isn't set up for the helpdesk. Please contact your administrator.")
        if user.oidc_subject is None:
            self.users.pin_subject(user.id, claims["sub"])  # the first sign-in fixes who this email belongs to
        elif user.oidc_subject != claims["sub"]:
            raise IdentityError("Please contact your administrator about this account.")
        return Principal(user.tenant_id, user.employee_id or user.id, user.role, "oidc", email, user.display_name,
                         user.id)


def bootstrap_platform_admins(users: Users, emails: list[str], tenant_id: str) -> None:
    """Create the first platform admins from a setting, as nobody exists yet to invite them."""
    for email in emails:
        if not users.find_by_email(email):
            users.create(tenant_id, email, "platform_admin")


@dataclass
class Identity:
    organisations: Organisations
    users: Users
    api_keys: ApiKeys
    audit: AuditLog
    verifier: "TokenVerifier | PasswordAccounts | None"
    passwords: "PasswordAccounts | None" = None
    profiles: Profiles | None = None


def create_identity(engine: Engine) -> Identity:
    """Set up accounts at startup: the first organisation, the first platform admins and token checks."""
    organisations, users = Organisations(engine), Users(engine)
    organisations.ensure(config.tenant)
    bootstrap_platform_admins(users, config.PLATFORM_ADMIN_EMAILS, config.TENANT_ID)
    identity = Identity(organisations, users, ApiKeys(engine), AuditLog(engine), None, profiles=Profiles(engine))
    if config.AUTH_MODE == "oidc":
        identity.verifier = TokenVerifier(config.OIDC_ISSUER, config.OIDC_CLIENT_ID, users)
    elif config.AUTH_MODE == "password":
        from app.auth.passwords import PasswordAccounts as Accounts  # it builds on this module

        identity.passwords = identity.verifier = Accounts(engine, users)
    return identity
