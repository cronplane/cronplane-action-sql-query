"""The database of `DATABASE_URL`: only the drivers and URL options the action allows."""

from __future__ import annotations

import socket
import ssl
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from .errors import SqlQueryError


class Kind(StrEnum):
    POSTGRES = "PostgreSQL"
    MYSQL = "MySQL"


# Each scheme of a standard URL: its database, its default port and the
# SQLAlchemy driver the action uses for it (an inner choice, never in the URL).
SCHEMES: Final = {
    "postgresql": (Kind.POSTGRES, 5432, "postgresql+pg8000"),
    "postgres": (Kind.POSTGRES, 5432, "postgresql+pg8000"),
    "mysql": (Kind.MYSQL, 3306, "mysql+pymysql"),
}
# Each option is safe to take from a secret: none reads a local file nor runs code.
OPTIONS: Final[dict[Kind, dict[str, frozenset[str] | None]]] = {
    Kind.POSTGRES: {
        "sslmode": frozenset({"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}),
        "sslrootcert": frozenset({"system"}),
        "application_name": None,
    },
    Kind.MYSQL: {
        # The action's own option: verify-full checks the server's certificate
        # against the system's authorities, and its name.
        "sslmode": frozenset({"disable", "verify-full"}),
        "charset": frozenset({"utf8mb4"}),
    },
}


@dataclass(frozen=True)
class Database:
    #: The URL SQLAlchemy reads: without the action's own options.
    url: URL
    kind: Kind
    host: str
    port: int
    tls: bool = False
    #: PostgreSQL: the `sslmode` of the URL, as libpq reads it.
    sslmode: str = "prefer"

    @classmethod
    def parse(cls, text: str) -> Database:
        try:
            url = make_url(text.strip())
        except ArgumentError as e:
            raise SqlQueryError(f"DATABASE_URL: not a database URL: {e}") from None
        name, plus, _driver = url.drivername.partition("+")
        if plus and name in SCHEMES:
            raise SqlQueryError(
                f"DATABASE_URL: the action chooses the driver; write it without a driver: {name}://…"
            )
        scheme = SCHEMES.get(url.drivername)
        if scheme is None:
            raise SqlQueryError(
                f"DATABASE_URL: the database {url.drivername} is not one of "
                f"{', '.join(sorted(SCHEMES))}"
            )
        kind, port, driver = scheme
        url = url.set(drivername=driver)
        host = url.host or ""
        if not host or host.startswith("/") or "," in host:
            raise SqlQueryError("DATABASE_URL: one host name or address is expected")
        options = OPTIONS[kind]
        for name, value in url.query.items():
            allowed = options.get(name, frozenset())
            values = (value,) if isinstance(value, str) else value
            if name not in options or (allowed is not None and not set(values) <= allowed):
                shown = ", ".join(
                    f"{o}={'|'.join(sorted(v))}" if v else o for o, v in sorted(options.items())
                )
                raise SqlQueryError(
                    f"DATABASE_URL: the option {name} is not allowed for {kind} (allowed: {shown})"
                )
        if kind is Kind.MYSQL:
            tls = url.query.get("sslmode") == "verify-full"
            return cls(url.difference_update_query(["sslmode"]), kind, host, url.port or port, tls)
        sslmode = str(url.query.get("sslmode", "prefer"))
        # pg8000 takes TLS as a context, not as URL options.
        bare = url.difference_update_query(["sslmode", "sslrootcert"])
        return cls(bare, kind, host, url.port or port, sslmode=sslmode)

    def postgres_tls(self) -> ssl.SSLContext | bool | None:
        """The TLS of a PostgreSQL connection, as pg8000 takes it: `False`
        never uses TLS, `None` tries it without checking the server, a context
        requires it and checks what `sslmode` asks."""
        if self.sslmode in ("disable", "allow"):
            return False
        if self.sslmode == "prefer":
            return None
        context = ssl.create_default_context()
        if self.sslmode == "require":
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        elif self.sslmode == "verify-ca":
            context.check_hostname = False
        return context

    @property
    def allow_line(self) -> str:
        """The host as the step's `network.allow` writes it."""
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"

    def connect(self, address: str, timeout: int) -> tuple[URL, dict[str, Any]]:
        """The URL and the driver's arguments to reach `address`, the checked
        address of the host, without a second resolution of its name."""
        if self.kind is Kind.POSTGRES:
            # The socket goes to the checked address; the URL keeps the name for TLS.
            sock = socket.create_connection((address, self.port), timeout)
            sock.settimeout(None)
            return self.url, {"sock": sock, "ssl_context": self.postgres_tls()}
        if self.tls:
            # The name is kept for the certificate: another address fails its check.
            return self.url, {"ssl": ssl.create_default_context(), "connect_timeout": timeout}
        return self.url.set(host=address), {"connect_timeout": timeout}
