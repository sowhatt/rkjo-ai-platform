"""Operator CLI for applications and API keys (no HTTP, no hardcoded keys).

Bootstrap the first administrator without any key in docker-compose:

    docker compose run --rm api python scripts/rkjo_apps.py create-app --name console --tenant platform
    docker compose run --rm api python scripts/rkjo_apps.py create-key --app <app_id> --role admin

then set RKJO_PLATFORM_ADMIN_TENANT=platform so this key may create apps in
other tenants through POST /v1/admin/apps.

With RKJO_SECURITY_PROFILE=distributed, the security authority must also allow
each (app, role) principal; this is a trusted operator step by design:

    python scripts/rkjo_apps.py grant-authority --app <app_id> --role operator
"""

from __future__ import annotations

import argparse
import json
import os
import sys


def _store():
    from rkjo_kernel.public_api.apps import PostgresApiAppStore

    url = os.getenv("RKJO_DATABASE_URL", "").strip()
    if not url:
        sys.exit("RKJO_DATABASE_URL is required.")
    store = PostgresApiAppStore(url)
    store.initialize_schema()
    return store


def _grant(app_id: str, role: str, *, enabled: bool) -> None:
    import psycopg

    from rkjo_kernel.security.authority import PostgreSQLSecurityAuthority, api_claim, user_claim

    url = os.getenv("RKJO_SECURITY_AUTHORITY_DATABASE_URL", "").strip()
    if not url:
        sys.exit("RKJO_SECURITY_AUTHORITY_DATABASE_URL is required.")
    app = _store().get_app(app_id)
    if app is None:
        sys.exit(f"Unknown application {app_id}.")
    principal = f"app:{app.app_id}#{role}"
    authority = PostgreSQLSecurityAuthority(url)
    actor = os.getenv("USER", "rkjo-apps-cli")
    for claim in (user_claim(app.tenant_id, principal), api_claim(app.tenant_id, principal, role)):
        with psycopg.connect(url) as conn:
            row = conn.execute("SELECT version FROM security_grants WHERE tenant_id=%s AND kind=%s AND subject_hash=%s",
                               claim[:3]).fetchone()
        authority.change(claim, enabled=enabled, expected_version=row[0] if row else 0, actor=actor)
    print(f"{'Granted' if enabled else 'Revoked'} {role} for {app.app_id} in tenant {app.tenant_id}.")


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create-app"); p.add_argument("--name", required=True); p.add_argument("--tenant", required=True)
    p = sub.add_parser("create-key"); p.add_argument("--app", required=True)
    p.add_argument("--role", choices=["viewer", "operator", "admin"], default="viewer")
    p = sub.add_parser("revoke-key"); p.add_argument("--app", required=True); p.add_argument("--key", required=True)
    sub.add_parser("list")
    for name in ("grant-authority", "revoke-authority"):
        p = sub.add_parser(name); p.add_argument("--app", required=True)
        p.add_argument("--role", choices=["viewer", "operator", "admin"], required=True)
    args = parser.parse_args(argv)

    if args.command == "create-app":
        app = _store().create_app(name=args.name, tenant_id=args.tenant)
        print(json.dumps({"app_id": app.app_id, "tenant_id": app.tenant_id, "name": app.name}))
    elif args.command == "create-key":
        issued = _store().issue_key(args.app, role=args.role)
        print(f"key_id={issued.key.key_id} role={issued.key.role}", file=sys.stderr)
        print("Store this key now, it will not be shown again:", file=sys.stderr)
        print(issued.secret)
    elif args.command == "revoke-key":
        sys.exit(0 if _store().revoke_key(args.app, args.key) else "Key not found or already revoked.")
    elif args.command == "list":
        for app in _store().list_apps():
            keys = ", ".join(f"{k.prefix}({k.role}{', revoked' if k.revoked_at else ''})" for k in app.keys)
            print(f"{app.app_id}  tenant={app.tenant_id}  name={app.name}  keys=[{keys}]")
    else:
        _grant(args.app, args.role, enabled=args.command == "grant-authority")


if __name__ == "__main__":
    main()
