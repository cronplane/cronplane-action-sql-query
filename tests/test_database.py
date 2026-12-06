"""The database of DATABASE_URL: PostgreSQL and safe options only."""

from __future__ import annotations

import socket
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


def test_sslrootcert_system_is_allowed_and_kept_out_of_the_driver_url() -> None:
    database = Database.parse("postgresql://u:p@h/x?sslrootcert=system&application_name=etl")
    assert database.host == "h"
    assert dict(database.url.query) == {"application_name": "etl"}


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
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        database = Database.parse(f"postgresql://u:p@db.acme.internal:{port}/crm?sslmode=require")
        url, arguments = database.connect("127.0.0.1", 10)
        sock = arguments["sock"]
        assert isinstance(sock, socket.socket)
        with sock:
            assert sock.getpeername() == ("127.0.0.1", port)
            assert sock.gettimeout() is None
    assert url.host == "db.acme.internal"
    assert "sslmode" not in url.query


def tls_of(sslmode: str) -> ssl.SSLContext | bool | None:
    return Database.parse(f"postgresql://u:p@h/x?sslmode={sslmode}").postgres_tls()


@pytest.mark.parametrize("sslmode", ["disable", "allow"])
def test_postgres_without_tls(sslmode: str) -> None:
    assert tls_of(sslmode) is False


def test_postgres_prefer_tries_tls_without_checking_it() -> None:
    assert tls_of("prefer") is None
    assert Database.parse("postgresql://u:p@h/x").postgres_tls() is None


@pytest.mark.parametrize(
    ("sslmode", "verify_mode", "check_hostname"),
    [
        ("require", ssl.CERT_NONE, False),
        ("verify-ca", ssl.CERT_REQUIRED, False),
        ("verify-full", ssl.CERT_REQUIRED, True),
    ],
)
def test_postgres_tls_checks_what_sslmode_asks(
    sslmode: str, verify_mode: ssl.VerifyMode, check_hostname: bool
) -> None:
    context = tls_of(sslmode)
    assert isinstance(context, ssl.SSLContext)
    assert (context.verify_mode, context.check_hostname) == (verify_mode, check_hostname)


@pytest.mark.parametrize(
    "option", ["sslmode=require", "ssl_ca=/etc/ca.pem", "init_command=SET+x%3D1", "charset=latin1"]
)
def test_an_unsafe_mysql_option_is_refused(option: str) -> None:
    with refused(f"the option {option.partition('=')[0]} is not allowed for MySQL"):
        Database.parse(f"mysql://u:p@h/x?{option}")
