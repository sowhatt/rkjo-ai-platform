import os

import psycopg
import pytest

from rkjo_health.rls import apply_migrations

DATABASE_URL = (
    os.getenv("RKJO_TEST_DATABASE_URL")
    or os.getenv("RKJO_DATABASE_URL")
    or "postgresql://rkjo:rkjo_password@localhost:5432/rkjo_test"
)


@pytest.fixture(scope="session")
def admin_url():
    """Owner/superuser URL, migrations applied. Fails loudly if required."""
    try:
        with psycopg.connect(DATABASE_URL) as connection:
            connection.execute("SELECT 1")
    except psycopg.OperationalError:
        if os.getenv("RKJO_REQUIRE_DB_TESTS") == "1":
            pytest.fail("PostgreSQL required but unavailable.")
        pytest.skip("PostgreSQL is unavailable.")

    with psycopg.connect(DATABASE_URL, autocommit=True) as admin:
        apply_migrations(admin)
    return DATABASE_URL
