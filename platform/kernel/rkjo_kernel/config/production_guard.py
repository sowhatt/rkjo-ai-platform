"""Refuse to start a production process with weak or missing secrets.

Run it before each production process starts::

    python -m rkjo_kernel.config.production_guard --role api

It reads only environment variables, prints the names of the problems it
finds (never their values) and exits with status 1 when any is found. It does
nothing outside production (``APP_ENV`` other than ``production``) unless
``--force`` is given, so local and CI runs are unaffected.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from urllib.parse import urlsplit

MIN_SECRET_LENGTH = 32

# Values shipped in docker-compose.yml, CI and docs. None may reach production.
KNOWN_WEAK_VALUES = frozenset(
    {
        "rkjo_password",
        "rkjo",
        "guest",
        "password",
        "changeme",
        "change-me",
        "secret",
        "docker-development-admin-key",
        "docker-development-jwt-secret-change-in-production",
        "rkjo-viewer-key",
        "rkjo-operator-key",
        "rkjo-admin-key",
        "ci-test-only-result-signing-key-12345678901234567890",
    }
)

API_KEY_VARS = (
    "RKJO_API_KEY",
    "RKJO_VIEWER_API_KEY",
    "RKJO_OPERATOR_API_KEY",
    "RKJO_ADMIN_API_KEY",
)

# Secrets each role must have. URLs are checked separately for their password.
REQUIRED_SECRETS: dict[str, tuple[str, ...]] = {
    "api": ("RKJO_JWT_SECRET",),
    "worker": ("RKJO_WORKFLOW_RESULT_SECRET",),
    "results": ("RKJO_WORKFLOW_RESULT_SECRET",),
    "outbox": (),
    "migrate": (),
}

REQUIRED_URLS: dict[str, tuple[str, ...]] = {
    "api": ("DATABASE_URL", "RABBITMQ_URL"),
    "worker": ("DATABASE_URL", "RABBITMQ_URL"),
    "results": ("RKJO_DATABASE_URL", "RABBITMQ_URL"),
    "outbox": ("RKJO_DATABASE_URL", "RABBITMQ_URL"),
    "migrate": ("DATABASE_URL",),
}

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _value(env: Mapping[str, str], name: str) -> str | None:
    raw = env.get(name)
    if raw is None:
        return None
    raw = raw.strip()
    return raw or None


def _secret_problem(name: str, value: str) -> str | None:
    if value.lower() in KNOWN_WEAK_VALUES:
        return f"{name} uses a known development default."
    if len(value) < MIN_SECRET_LENGTH:
        return f"{name} must be at least {MIN_SECRET_LENGTH} characters."
    return None


def check(env: Mapping[str, str], role: str) -> list[str]:
    """Return a list of problems (empty when the environment is fit)."""

    if role not in REQUIRED_SECRETS:
        raise ValueError(f"Unknown role {role!r}.")

    problems: list[str] = []

    if (_value(env, "DEBUG") or "false").lower() not in {"0", "false", "no", "off"}:
        problems.append("DEBUG must be false in production.")

    for name in REQUIRED_SECRETS[role]:
        value = _value(env, name)
        if value is None:
            problems.append(f"{name} is required.")
            continue
        problem = _secret_problem(name, value)
        if problem:
            problems.append(problem)

    if role == "api":
        configured = {
            name: value
            for name in API_KEY_VARS
            if (value := _value(env, name)) is not None
        }
        if not configured:
            problems.append(
                "At least one API key (RKJO_ADMIN_API_KEY, RKJO_OPERATOR_API_KEY, "
                "RKJO_VIEWER_API_KEY or RKJO_API_KEY) is required."
            )
        for name, value in configured.items():
            problem = _secret_problem(name, value)
            if problem:
                problems.append(problem)
        if len(set(configured.values())) != len(configured):
            problems.append("API keys of different roles must be distinct.")

    for name in REQUIRED_URLS[role]:
        value = _value(env, name)
        if value is None:
            problems.append(f"{name} is required.")
            continue
        parts = urlsplit(value)
        password = parts.password or ""
        if not password:
            problems.append(f"{name} has no password.")
        elif password.lower() in KNOWN_WEAK_VALUES:
            problems.append(f"{name} uses a known development password.")
        if (parts.hostname or "") in LOCAL_HOSTS and not _value(
            env, "RKJO_ALLOW_LOCAL_SERVICES"
        ):
            problems.append(
                f"{name} points at localhost; set RKJO_ALLOW_LOCAL_SERVICES=1 "
                "if that is intended."
            )

    return problems


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--role", required=True, choices=sorted(REQUIRED_SECRETS))
    parser.add_argument(
        "--force",
        action="store_true",
        help="Check even when APP_ENV is not production.",
    )
    args = parser.parse_args(argv)
    env = os.environ if env is None else env

    app_env = (_value(env, "APP_ENV") or "local").lower()
    if app_env != "production" and not args.force:
        print(f"production_guard: APP_ENV={app_env}, skipping checks.")
        return 0

    problems = check(env, args.role)
    if problems:
        print(f"production_guard: refusing to start role {args.role}:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    print(f"production_guard: role {args.role} configuration OK.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
