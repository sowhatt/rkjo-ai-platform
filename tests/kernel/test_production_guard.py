import secrets

import pytest

from rkjo_kernel.config.production_guard import check, main


def strong() -> str:
    return secrets.token_urlsafe(48)


def good_env() -> dict[str, str]:
    db_password = strong()
    mq_password = strong()
    return {
        "APP_ENV": "production",
        "DEBUG": "false",
        "DATABASE_URL": f"postgresql://rkjo:{db_password}@postgres:5432/rkjo",
        "RKJO_DATABASE_URL": f"postgresql://rkjo:{db_password}@postgres:5432/rkjo",
        "RABBITMQ_URL": f"amqp://rkjo:{mq_password}@rabbitmq:5672/",
        "RKJO_JWT_SECRET": strong(),
        "RKJO_ADMIN_API_KEY": strong(),
        "RKJO_OPERATOR_API_KEY": strong(),
        "RKJO_WORKFLOW_RESULT_SECRET": strong(),
    }


@pytest.mark.parametrize("role", ["api", "worker", "results", "outbox", "migrate"])
def test_strong_configuration_passes(role):
    assert check(good_env(), role) == []


def test_compose_development_defaults_are_refused():
    env = good_env()
    env["RKJO_JWT_SECRET"] = "docker-development-jwt-secret-change-in-production"
    env["RKJO_ADMIN_API_KEY"] = "rkjo-admin-key"
    env["DATABASE_URL"] = "postgresql://rkjo:rkjo_password@postgres:5432/rkjo"

    problems = check(env, "api")

    assert any("RKJO_JWT_SECRET" in p for p in problems)
    assert any("RKJO_ADMIN_API_KEY" in p for p in problems)
    assert any("DATABASE_URL" in p for p in problems)


def test_missing_and_short_secrets_are_refused():
    env = good_env()
    del env["RKJO_WORKFLOW_RESULT_SECRET"]
    assert "RKJO_WORKFLOW_RESULT_SECRET is required." in check(env, "worker")

    env["RKJO_WORKFLOW_RESULT_SECRET"] = "short"
    assert any("at least 32" in p for p in check(env, "worker"))


def test_api_needs_a_key_and_distinct_keys():
    env = good_env()
    del env["RKJO_ADMIN_API_KEY"]
    del env["RKJO_OPERATOR_API_KEY"]
    assert any("At least one API key" in p for p in check(env, "api"))

    shared = strong()
    env["RKJO_ADMIN_API_KEY"] = shared
    env["RKJO_VIEWER_API_KEY"] = shared
    assert any("distinct" in p for p in check(env, "api"))


def test_debug_and_localhost_are_refused():
    env = good_env()
    env["DEBUG"] = "true"
    env["RABBITMQ_URL"] = f"amqp://rkjo:{strong()}@localhost:5672/"
    problems = check(env, "outbox")
    assert "DEBUG must be false in production." in problems
    assert any("localhost" in p for p in problems)

    env["DEBUG"] = "false"
    env["RKJO_ALLOW_LOCAL_SERVICES"] = "1"
    assert check(env, "outbox") == []


def test_problems_never_print_secret_values(capsys):
    env = good_env()
    env["RKJO_JWT_SECRET"] = "tooshort-but-private"
    assert main(["--role", "api"], env=env) == 1
    captured = capsys.readouterr()
    assert "tooshort-but-private" not in captured.out + captured.err


def test_skips_outside_production():
    assert main(["--role", "api"], env={"APP_ENV": "local"}) == 0
    assert main(["--role", "api", "--force"], env={"APP_ENV": "local"}) == 1
