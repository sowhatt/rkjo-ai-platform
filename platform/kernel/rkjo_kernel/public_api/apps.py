"""Applications, their tenants and their API keys.

Each application that consumes RKJO (a web app, a mobile app, a script) is
registered once by an administrator. It is bound to exactly one tenant and
receives one or more API keys, each carrying one role. Keys are shown once at
creation; only a keyed hash is stored, so a database leak does not leak keys.

Key format: ``rk_<key_id>_<secret>``. ``rk_<key_id>`` is the public prefix used
to recognise a key in listings and logs.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Protocol
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

KEY_PREFIX = "rk_"
ROLES = ("viewer", "operator", "admin")
_KEY_RE = re.compile(r"^rk_([0-9a-f]{16})_([A-Za-z0-9_-]{32,})$")
_TENANT_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,62}$")
LAST_USED_RESOLUTION = timedelta(seconds=60)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def looks_like_app_key(value: str | None) -> bool:
    return bool(value) and value.startswith(KEY_PREFIX)


def hash_key(raw_key: str) -> str:
    """Keyed hash when RKJO_API_KEY_PEPPER is set, plain SHA-256 otherwise."""
    pepper = (os.getenv("RKJO_API_KEY_PEPPER") or "").strip()
    if pepper:
        return "h1:" + hmac.new(pepper.encode(), raw_key.encode(), hashlib.sha256).hexdigest()
    return "s1:" + hashlib.sha256(raw_key.encode()).hexdigest()


def generate_key() -> tuple[str, str, str]:
    """Return (key_id, prefix, raw_key)."""
    key_id = secrets.token_hex(8)
    prefix = f"{KEY_PREFIX}{key_id}"
    return key_id, prefix, f"{prefix}_{secrets.token_urlsafe(32)}"


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:40] or "app"


def validate_tenant_id(tenant_id: str) -> str:
    tenant_id = (tenant_id or "").strip()
    if not _TENANT_RE.match(tenant_id):
        raise ValueError("tenant_id must be 2-63 chars of a-z, 0-9, '.', '_' or '-'.")
    return tenant_id


def validate_role(role: str) -> str:
    if role not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}.")
    return role


@dataclass(frozen=True, slots=True)
class ApiKeyInfo:
    key_id: str
    app_id: str
    prefix: str
    role: str
    created_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ApiApp:
    app_id: str
    tenant_id: str
    name: str
    created_at: datetime
    keys: tuple[ApiKeyInfo, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class IssuedKey:
    key: ApiKeyInfo
    secret: str


@dataclass(frozen=True, slots=True)
class ResolvedAppKey:
    app_id: str
    tenant_id: str
    role: str
    key_id: str

    @property
    def subject(self) -> str:
        return f"app:{self.app_id}"


class AppNotFound(LookupError):
    pass


class AppConflict(ValueError):
    pass


class ApiAppStore(Protocol):
    def create_app(self, *, name: str, tenant_id: str) -> ApiApp: ...
    def get_app(self, app_id: str) -> ApiApp | None: ...
    def list_apps(self, *, tenant_id: str | None = None) -> list[ApiApp]: ...
    def issue_key(self, app_id: str, *, role: str) -> IssuedKey: ...
    def revoke_key(self, app_id: str, key_id: str) -> bool: ...
    def resolve(self, raw_key: str) -> ResolvedAppKey | None: ...


def _parse_raw_key(raw_key: str | None) -> str | None:
    if not raw_key:
        return None
    match = _KEY_RE.match(raw_key.strip())
    return match.group(1) if match else None


class InMemoryApiAppStore:
    """Process-local store for tests and single-process demos."""

    def __init__(self) -> None:
        self._apps: dict[str, ApiApp] = {}
        self._keys: dict[str, tuple[ApiKeyInfo, str]] = {}
        self._lock = threading.Lock()

    def create_app(self, *, name: str, tenant_id: str) -> ApiApp:
        name, tenant_id = _clean_name(name), validate_tenant_id(tenant_id)
        with self._lock:
            if any(a.tenant_id == tenant_id and a.name == name for a in self._apps.values()):
                raise AppConflict("An application with this name already exists in the tenant.")
            app = ApiApp(app_id=f"app_{uuid4().hex[:16]}", tenant_id=tenant_id, name=name, created_at=utc_now())
            self._apps[app.app_id] = app
            return app

    def _with_keys(self, app: ApiApp) -> ApiApp:
        keys = tuple(sorted((k for k, _ in self._keys.values() if k.app_id == app.app_id), key=lambda k: k.created_at))
        return replace(app, keys=keys)

    def get_app(self, app_id: str) -> ApiApp | None:
        app = self._apps.get(app_id)
        return self._with_keys(app) if app else None

    def list_apps(self, *, tenant_id: str | None = None) -> list[ApiApp]:
        apps = [a for a in self._apps.values() if tenant_id is None or a.tenant_id == tenant_id]
        return [self._with_keys(a) for a in sorted(apps, key=lambda a: a.created_at)]

    def issue_key(self, app_id: str, *, role: str) -> IssuedKey:
        validate_role(role)
        with self._lock:
            if app_id not in self._apps:
                raise AppNotFound(app_id)
            key_id, prefix, raw = generate_key()
            info = ApiKeyInfo(key_id=key_id, app_id=app_id, prefix=prefix, role=role, created_at=utc_now())
            self._keys[key_id] = (info, hash_key(raw))
            return IssuedKey(key=info, secret=raw)

    def revoke_key(self, app_id: str, key_id: str) -> bool:
        with self._lock:
            entry = self._keys.get(key_id)
            if entry is None or entry[0].app_id != app_id or entry[0].revoked_at is not None:
                return False
            self._keys[key_id] = (replace(entry[0], revoked_at=utc_now()), entry[1])
            return True

    def resolve(self, raw_key: str) -> ResolvedAppKey | None:
        key_id = _parse_raw_key(raw_key)
        entry = self._keys.get(key_id) if key_id else None
        if entry is None:
            return None
        info, stored_hash = entry
        if info.revoked_at is not None or not hmac.compare_digest(stored_hash, hash_key(raw_key.strip())):
            return None
        app = self._apps.get(info.app_id)
        if app is None:
            return None
        self._keys[key_id] = (replace(info, last_used_at=utc_now()), stored_hash)
        return ResolvedAppKey(app_id=app.app_id, tenant_id=app.tenant_id, role=info.role, key_id=key_id)


def _clean_name(name: str) -> str:
    name = (name or "").strip()
    if not name or len(name) > 120:
        raise ValueError("Application name must be 1-120 characters.")
    return name


SCHEMA = """
CREATE TABLE IF NOT EXISTS rkjo_api_apps (
    app_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, name)
);
CREATE TABLE IF NOT EXISTS rkjo_api_keys (
    key_id TEXT PRIMARY KEY,
    app_id TEXT NOT NULL REFERENCES rkjo_api_apps(app_id) ON DELETE CASCADE,
    prefix TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK (role IN ('viewer', 'operator', 'admin')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_used_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS rkjo_api_keys_app_idx ON rkjo_api_keys(app_id);
"""


class PostgresApiAppStore:
    def __init__(self, database_url: str) -> None:
        if not database_url or not database_url.strip():
            raise ValueError("database_url must not be empty.")
        self.database_url = database_url

    def _connect(self):
        return psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=5)

    def initialize_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(SCHEMA)

    def create_app(self, *, name: str, tenant_id: str) -> ApiApp:
        name, tenant_id = _clean_name(name), validate_tenant_id(tenant_id)
        app_id = f"app_{uuid4().hex[:16]}"
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "INSERT INTO rkjo_api_apps (app_id, tenant_id, name) VALUES (%s, %s, %s) RETURNING *",
                    (app_id, tenant_id, name),
                ).fetchone()
        except psycopg.errors.UniqueViolation as exc:
            raise AppConflict("An application with this name already exists in the tenant.") from exc
        return ApiApp(app_id=row["app_id"], tenant_id=row["tenant_id"], name=row["name"], created_at=row["created_at"])

    def _load(self, conn, where: str, params: tuple) -> list[ApiApp]:
        apps = conn.execute(f"SELECT * FROM rkjo_api_apps {where} ORDER BY created_at, app_id", params).fetchall()
        if not apps:
            return []
        keys = conn.execute(
            "SELECT key_id, app_id, prefix, role, created_at, last_used_at, revoked_at FROM rkjo_api_keys "
            "WHERE app_id = ANY(%s) ORDER BY created_at, key_id",
            ([a["app_id"] for a in apps],),
        ).fetchall()
        by_app: dict[str, list[ApiKeyInfo]] = {}
        for k in keys:
            by_app.setdefault(k["app_id"], []).append(ApiKeyInfo(**k))
        return [
            ApiApp(app_id=a["app_id"], tenant_id=a["tenant_id"], name=a["name"], created_at=a["created_at"],
                   keys=tuple(by_app.get(a["app_id"], ())))
            for a in apps
        ]

    def get_app(self, app_id: str) -> ApiApp | None:
        with self._connect() as conn:
            found = self._load(conn, "WHERE app_id = %s", (app_id,))
        return found[0] if found else None

    def list_apps(self, *, tenant_id: str | None = None) -> list[ApiApp]:
        with self._connect() as conn:
            if tenant_id is None:
                return self._load(conn, "", ())
            return self._load(conn, "WHERE tenant_id = %s", (tenant_id,))

    def issue_key(self, app_id: str, *, role: str) -> IssuedKey:
        validate_role(role)
        key_id, prefix, raw = generate_key()
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "INSERT INTO rkjo_api_keys (key_id, app_id, prefix, key_hash, role) VALUES (%s, %s, %s, %s, %s) "
                    "RETURNING key_id, app_id, prefix, role, created_at, last_used_at, revoked_at",
                    (key_id, app_id, prefix, hash_key(raw), role),
                ).fetchone()
        except psycopg.errors.ForeignKeyViolation as exc:
            raise AppNotFound(app_id) from exc
        return IssuedKey(key=ApiKeyInfo(**row), secret=raw)

    def revoke_key(self, app_id: str, key_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE rkjo_api_keys SET revoked_at = NOW() WHERE app_id = %s AND key_id = %s AND revoked_at IS NULL",
                (app_id, key_id),
            )
            return cur.rowcount == 1

    def resolve(self, raw_key: str) -> ResolvedAppKey | None:
        key_id = _parse_raw_key(raw_key)
        if key_id is None:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT k.key_id, k.key_hash, k.role, k.last_used_at, a.app_id, a.tenant_id "
                "FROM rkjo_api_keys k JOIN rkjo_api_apps a ON a.app_id = k.app_id "
                "WHERE k.key_id = %s AND k.revoked_at IS NULL",
                (key_id,),
            ).fetchone()
            if row is None or not hmac.compare_digest(row["key_hash"], hash_key(raw_key.strip())):
                return None
            if row["last_used_at"] is None or row["last_used_at"] < utc_now() - LAST_USED_RESOLUTION:
                conn.execute("UPDATE rkjo_api_keys SET last_used_at = NOW() WHERE key_id = %s", (key_id,))
        return ResolvedAppKey(app_id=row["app_id"], tenant_id=row["tenant_id"], role=row["role"], key_id=row["key_id"])
