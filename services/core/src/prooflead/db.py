"""Database sessions that carry the account and staff rights of one request."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any

from pydantic import Field
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase


class Role(StrEnum):
    owner = "owner"
    admin = "admin"
    member = "member"
    billing = "billing"


class StaffRole(StrEnum):
    superadmin = "superadmin"
    support = "support"
    operations = "operations"
    finance = "finance"
    compliance = "compliance"


@dataclass(frozen=True)
class AccessContext:
    user_id: str
    account_id: str | None
    role: Role | None
    staff: StaffRole | None
    mfa: bool
    # There is one superadmin, so nobody else can approve a change.
    sole: bool = False
    # A staff member who looks at the screens of this account. It can only read.
    view: bool = False


# A row version from a client. The range fits the PostgreSQL integer column.
Version = Annotated[int, Field(ge=1, le=2**31 - 1)]


class Base(DeclarativeBase):
    metadata = MetaData(schema="core")


# The row security policies read these settings. "true" limits them to the transaction.
_SET_ACCESS = text(
    "SELECT set_config('app.account_id', :account_id, true), set_config('app.staff', :staff, true)"
)


class Database:
    def __init__(self, url: str, **engine_options: Any) -> None:
        # The ping replaces a connection that the server closed.
        self._engine = create_async_engine(url, pool_pre_ping=True, **engine_options)
        self._sessions = async_sessionmaker(self._engine, expire_on_commit=False)

    @asynccontextmanager
    async def session(self, ctx: AccessContext) -> AsyncIterator[AsyncSession]:
        """One transaction. It commits at the end, and rolls back on an error.

        Do not commit inside the block. The next transaction has no account and sees no rows.
        """
        # Staff rights need two-factor login.
        staff = ctx.staff if ctx.staff and ctx.mfa else ""
        async with self._sessions() as session, session.begin():
            await session.execute(
                _SET_ACCESS, {"account_id": ctx.account_id or "", "staff": str(staff)}
            )
            yield session

    async def dispose(self) -> None:
        await self._engine.dispose()
