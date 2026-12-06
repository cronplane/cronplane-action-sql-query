"""The database of DATABASE_URL: PostgreSQL and safe options only."""

from __future__ import annotations

import ssl

import pytest

from sql_query.database import Database, Kind
from tests.helpers import refused


def test_a_postgres_url_gives_its_host_and_port() -> None:
    database = Database.parse("postgresql://u:p@db.acme.internal/crm?sslmode=verify-full")
    assert (database.kind, database.host, database.port, database.allow_line) == (
        Kind.POSTGRES, "db.acme.internal", 5432, "db.acme.internal:5432"
    )  # fmt: skip


def test_postgres_is_another_name_of_postgresql() -> None:
    assert Database.parse("postgres://u:p@db.acme.internal/crm").kind is Kind.POSTGRES


def test_an_ipv6_host_is_written_in_brackets() -> None:
    assert Database.parse("postgresql://u:p@[::1]:6543/x").allow_line == "[::1]:6543"


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("not a url", "not a database URL"),
        ("sqlite:///x", "the database sqlite is not one of mysql, postgres, postgresql"),
        ("postgresql+psycopg://u:p@h/x", "write it without a driver: postgresql://"),
        ("postgres+pg8000://u:p@h/x", "write it without a driver: postgres://"),
        ("mysql+pymysql://u:p@h/x", "write it without a driver: mysql://"),
        ("postgresql://u:p@/x?host=/tmp", "one host name or address"),
        ("postgresql://u:p@h/x?sslkey=/etc/key", "the option sslkey is not allowed"),
        ("postgresql://u:p@h/x?sslrootcert=/etc/ca", "the option sslrootcert"),
        ("postgresql://u:p@h/x?sslmode=sometimes", "the option sslmode"),
    ],
)
def test_an_unsafe_url_is_refused(url: str, message: str) -> None:
    with refused(message):
        Database.parse(url)


def test_sslrootcert_system_is_allowed() -> None:
    assert Database.parse("postgresql://u:p@h/x?sslrootcert=system").host == "h"


def test_a_mysql_url_gives_its_host_and_default_port() -> None:
    database = Database.parse("mysql://u:p@db.acme.internal/crm?charset=utf8mb4")
    assert (database.kind, database.port, database.tls) == (Kind.MYSQL, 3306, False)
    url, arguments = database.connect("10.0.0.5", 10)
    assert (url.host, arguments) == ("10.0.0.5", {"connect_timeout": 10})


def test_mysql_verify_full_checks_the_certificate_against_the_host_name() -> None:
    database = Database.parse("mysql://u:p@db.acme.internal/crm?sslmode=verify-full")
    url, arguments = database.connect("10.0.0.5", 10)
    assert database.tls
    assert url.host == "db.acme.internal"
    assert "sslmode" not in url.query
    context = arguments["ssl"]
    assert isinstance(context, ssl.SSLContext)
    assert context.check_hostname
    assert context.verify_mode == ssl.CERT_REQUIRED


def test_a_postgres_url_connects_to_the_checked_address() -> None:
    database = Database.parse("postgresql://u:p@db.acme.internal/crm")
    url, arguments = database.connect("10.0.0.5", 10)
    assert (url.host, arguments) == (
        "db.acme.internal",
        {"hostaddr": "10.0.0.5", "connect_timeout": 10},
    )


@pytest.mark.parametrize(
    "option", ["sslmode=require", "ssl_ca=/etc/ca.pem", "init_command=SET+x%3D1", "charset=latin1"]
)
def test_an_unsafe_mysql_option_is_refused(option: str) -> None:
    with refused(f"the option {option.partition('=')[0]} is not allowed for MySQL"):
        Database.parse(f"mysql://u:p@h/x?{option}")
