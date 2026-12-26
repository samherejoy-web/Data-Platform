"""Takes credits from the lots of one payment, for money that went back.

Use it only in a staff or worker session. It uses private parts of the credit service, because
the ledger, the lots and the lock must work in the same way there and here.
"""

from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.credits import service as credits
from prooflead.credits.models import Source

_OPEN_LOTS = text(
    "SELECT id, remaining FROM core.credit_lots WHERE account_id = :account"
    " AND id = ANY(:lots) AND remaining > 0 ORDER BY ends_at NULLS LAST, id"
)


async def take_back(
    session: AsyncSession, account: str, lots: Sequence[int], amount: int, source: Source, key: str
) -> int:
    """Takes what remains of these lots, and nothing that an open hold needs.

    Gives the number of credits that it took. Use a new key for each call.
    """
    now = await credits.lock_account(session, account)
    amount = min(amount, await credits._available(session, account))
    taken = 0
    values = {"account": account, "lots": list(lots)}
    for lot in (await session.execute(_OPEN_LOTS, values)).all():
        part = min(lot.remaining, amount - taken)
        if part <= 0:
            break
        # One row for each lot. When the trigger of the ledger can change one lot, give the ID of
        # the lot to the row, and remove the direct change.
        await session.execute(credits._CUT_LOT, {"id": lot.id, "credits": part})
        await credits._add(
            session, account, "adjust", -part, now,
            source=source, key=f"{key}:{lot.id}", hash=credits.request_hash(credits=part),
        )  # fmt: skip
        taken += part
    return taken
