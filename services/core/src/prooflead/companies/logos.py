"""The logos of the companies: an upload by the staff, or a copy from the address in the data.

The address comes from a file, so it is hostile. The copy uses only HTTPS on the normal port, and
only addresses of the public internet. It connects to the same address that it examined, so a
second DNS answer cannot send it to a private server.
"""

import asyncio
import hashlib
import io
import ipaddress
import logging
import re
import socket
import uuid
from collections.abc import Awaitable, Callable, Iterable
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx2
from PIL import Image
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.audit import record
from prooflead.brand.images import MAX_BYTES, clean_logo
from prooflead.db import AccessContext, Database
from prooflead.errors import ApiError
from prooflead.jobs import WORKER
from prooflead.storage import Storage

log = logging.getLogger("prooflead.logos")

KEY = re.compile(r"[0-9a-f]{64}\.(png|jpg|webp|svg)")
SIDE = 128
_REDIRECTS = 3
_SECONDS = 10
_BATCH = 100
Resolve = Callable[[str], Awaitable[list[str]]]

_NEW = text("""
    SELECT c.id, c.domain, c.attributes ->> 'logo_url' AS url FROM core.companies c
    LEFT JOIN core.company_logos l ON l.domain = c.domain
    WHERE c.attributes ? 'logo_url' AND c.domain IS NOT NULL AND c.status = 'active'
      AND c.id > :after
      AND (l.domain IS NULL
           OR (l.source = 'copy' AND l.source_url IS DISTINCT FROM c.attributes ->> 'logo_url'))
    ORDER BY c.id LIMIT :rows
""")
_SAVE = text("""
    INSERT INTO core.company_logos (domain, key, source, source_url, updated_by)
    VALUES (:domain, :key, :source, :url, :by)
    ON CONFLICT (domain) DO UPDATE SET key = excluded.key, source = excluded.source,
        source_url = excluded.source_url, updated_by = excluded.updated_by, updated_at = now()
    WHERE excluded.source = 'staff' OR company_logos.source = 'copy'
""")


class NoLogo(Exception):
    """The address gives no usable image."""


async def _addresses(host: str) -> list[str]:
    found = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return [str(item[4][0]) for item in found]


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        # These forms carry an IPv4 address in them.
        inner = ip.ipv4_mapped or ip.sixtofour or (ip.teredo and ip.teredo[1])
        if inner:
            return False
        if ip in ipaddress.ip_network("64:ff9b::/96"):
            return False
    return ip.is_global and not ip.is_multicast


async def fetch(http: httpx2.AsyncClient, url: str, resolve: Resolve = _addresses) -> bytes:
    """The bytes of the address. NoLogo if the address is not safe or does not answer."""
    try:
        async with asyncio.timeout(_SECONDS):
            for _ in range(_REDIRECTS + 1):
                data, moved = await _one(http, url, resolve)
                if moved is None:
                    return data
                url = urljoin(url, moved)
    except (httpx2.HTTPError, httpx2.InvalidURL, OSError, TimeoutError, ValueError) as error:
        raise NoLogo(type(error).__name__) from None
    raise NoLogo("redirects")


async def _one(http: httpx2.AsyncClient, url: str, resolve: Resolve) -> tuple[bytes, str | None]:
    parts = urlsplit(url)
    host = (parts.hostname or "").encode("idna").decode()
    if parts.scheme != "https" or parts.port not in (None, 443) or parts.username or not host:
        raise NoLogo("address")
    found = await resolve(host)
    # One private address in the answer makes the full name unsafe.
    if not found or not all(_is_public(one) for one in found):
        raise NoLogo("address")
    target = f"[{found[0]}]" if ":" in found[0] else found[0]
    path = parts.path or "/"
    request = http.build_request(
        "GET",
        httpx2.URL(f"https://{target}{path}" + (f"?{parts.query}" if parts.query else "")),
        headers={"host": host, "accept": "image/*", "accept-encoding": "identity"},
        # The certificate must be for the name and not for the number.
        extensions={"sni_hostname": host},
    )
    response = await http.send(request, stream=True, follow_redirects=False)
    try:
        if response.is_redirect:
            return b"", response.headers.get("location", "")
        if response.status_code != 200:
            raise NoLogo(str(response.status_code))
        data = bytearray()
        async for chunk in response.aiter_raw():
            data += chunk
            if len(data) > MAX_BYTES:
                raise NoLogo("size")
        return bytes(data), None
    finally:
        await response.aclose()


def small(data: bytes) -> tuple[bytes, str]:
    """A safe image for a cell, and the end of its name."""
    image = clean_logo(data)
    if image.extension == "svg":
        return image.data, "svg"
    with Image.open(io.BytesIO(image.data)) as opened:
        opened.thumbnail((SIDE, SIDE))
        output = io.BytesIO()
        opened.save(output, "PNG")
    return output.getvalue(), "png"


async def _store(storage: Storage, data: bytes) -> str:
    content, extension = await asyncio.to_thread(small, data)
    key = f"{hashlib.sha256(content).hexdigest()}.{extension}"
    await storage.put(f"logos/{key}", content)
    return key


async def copy_new(
    database: Database,
    storage: Storage,
    http: httpx2.AsyncClient,
    after: uuid.UUID,
    resolve: Resolve = _addresses,
) -> uuid.UUID | None:
    """Copies the next logos. The result is the last company, or None at the end."""
    async with database.session(WORKER) as session:
        rows = (await session.execute(_NEW, {"after": after, "rows": _BATCH})).all()
    done: set[str] = set()
    for row in rows:
        if row.domain in done:
            continue
        done.add(row.domain)
        key = None
        try:
            key = await _store(storage, await fetch(http, row.url, resolve))
        except (NoLogo, ApiError) as error:
            # The same address does not get a second try, so a bad file cannot make many requests.
            log.info("no logo", extra={"reason": str(error)})
        values = {"domain": row.domain, "key": key, "source": "copy", "url": row.url, "by": None}
        async with database.session(WORKER) as session:
            await session.execute(_SAVE, values)
    return rows[-1].id if len(rows) == _BATCH else None


async def copy_logos(
    database: Database, storage: Storage, http: httpx2.AsyncClient, seconds: float = 300
) -> None:
    """Copies the new logos, again and again."""
    after: uuid.UUID | None = None
    while True:
        try:
            after = await copy_new(database, storage, http, after or uuid.UUID(int=0))
        except Exception as error:
            log.error("logos wait", extra={"error": type(error).__name__})
            after = None
        if after is None:
            await asyncio.sleep(seconds)


async def keys_of(session: AsyncSession, domains: Iterable[str]) -> dict[str, str]:
    rows = await session.execute(
        text(
            "SELECT domain, key FROM core.company_logos"
            " WHERE key IS NOT NULL AND domain = ANY(CAST(:domains AS text[]))"
        ),
        {"domains": list(domains)},
    )
    return {row.domain: row.key for row in rows}


async def is_known(session: AsyncSession, key: str) -> bool:
    query = text("SELECT EXISTS (SELECT FROM core.company_logos WHERE key = :key)")
    return bool(await session.scalar(query, {"key": key}))


async def upload(
    database: Database, storage: Storage, ctx: AccessContext, company: uuid.UUID, data: bytes
) -> str:
    """The logo from the staff. A copy does not replace it."""
    async with database.session(ctx) as session:
        domain = await _domain(session, company)
    key = await _store(storage, data)
    async with database.session(ctx) as session:
        values: dict[str, Any] = {"domain": domain, "key": key, "source": "staff", "url": None}
        await session.execute(_SAVE, values | {"by": ctx.user_id})
        await record(session, ctx, "company.logo", f"company:{company}", None, {"key": key})
    return key


async def remove(session: AsyncSession, ctx: AccessContext, company: uuid.UUID) -> None:
    """The company shows its letters again. A row without a key keeps the copy away."""
    values = {"domain": await _domain(session, company), "key": None, "source": "staff"}
    await session.execute(_SAVE, values | {"url": None, "by": ctx.user_id})
    await record(session, ctx, "company.logo", f"company:{company}", None, {"key": None})


async def _domain(session: AsyncSession, company: uuid.UUID) -> str:
    domain = await session.scalar(
        text("SELECT domain FROM core.companies WHERE id = :id AND status = 'active'"),
        {"id": company},
    )
    if domain is None:
        raise ApiError(422, "no_domain", "This company does not exist, or it has no domain.")
    return str(domain)
