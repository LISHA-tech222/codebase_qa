"""
Chooses the database the tests may use, and refuses anything not on this machine.
"""

import os
from urllib.parse import parse_qs, urlparse

from dotenv import dotenv_values

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
ENV_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")


class UnsafeTestDatabase(Exception):
    pass


def check_local(url: str) -> str:
    """Return url if it can only connect to this machine, otherwise raise."""
    parsed = urlparse(url)
    if parsed.scheme not in ("postgresql", "postgres"):
        raise UnsafeTestDatabase("TEST_DATABASE_URL must start with postgresql://")
    if (parsed.hostname or "") not in LOCAL_HOSTS:
        # Never echo the URL: it contains the password.
        raise UnsafeTestDatabase(
            f"Refusing to run tests: host {parsed.hostname!r} is not local. "
            f"TEST_DATABASE_URL must use one of {sorted(LOCAL_HOSTS)}."
        )
    # libpq lets these query parameters override the host in the URL.
    overrides = {"host", "hostaddr", "service"} & set(parse_qs(parsed.query))
    if overrides:
        raise UnsafeTestDatabase(
            f"Refusing to run tests: {sorted(overrides)} in TEST_DATABASE_URL "
            "can redirect the connection."
        )
    return url


def use_test_database() -> None:
    """Point DATABASE_URL (and friends) at the checked TEST_DATABASE_URL."""
    url = os.environ.get("TEST_DATABASE_URL") or dotenv_values(ENV_FILE).get("TEST_DATABASE_URL")
    if not url:
        raise UnsafeTestDatabase(
            "Refusing to run tests: set TEST_DATABASE_URL to a local Postgres "
            "database with pgvector. DATABASE_URL is deliberately not used."
        )
    check_local(url)
    os.environ["DATABASE_URL"] = url
    os.environ["PSYCOPG_DB_URL"] = url
    os.environ["DOTENV_NO_OVERRIDE"] = "1"
    # .env holds real Langfuse keys: without this, test runs send traces there.
    os.environ["LANGFUSE_TRACING_ENABLED"] = "false"
    # libpq would use this instead of resolving the host in the URL.
    os.environ.pop("PGHOSTADDR", None)
