import os

import pytest

from db_guard import LOCAL_HOSTS, UnsafeTestDatabase, check_local


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:p@localhost:5432/codeqa_test",
        "postgresql://u:p@127.0.0.1:55432/codeqa_test",
        "postgresql://u:p@[::1]/codeqa_test",
    ],
)
def test_local_databases_are_allowed(url):
    assert check_local(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:p@ep-example.aws.neon.tech/db?sslmode=require",
        "postgresql://u:p@localhost.example.com/db",
        "postgresql://u:p@10.0.0.5/db",
        "postgresql://u:p@/db",
        "postgresql://u:p@localhost/db?host=ep-example.aws.neon.tech",
        "postgresql://u:p@localhost/db?hostaddr=10.0.0.5",
        "sqlite:///test.db",
    ],
)
def test_anything_else_is_refused(url):
    with pytest.raises(UnsafeTestDatabase):
        check_local(url)


def test_the_application_is_pointed_at_the_local_test_database():
    from db import ASYNC_DB_URL

    assert any(host in ASYNC_DB_URL for host in LOCAL_HOSTS)
    assert os.environ["DATABASE_URL"] == os.environ["PSYCOPG_DB_URL"]
