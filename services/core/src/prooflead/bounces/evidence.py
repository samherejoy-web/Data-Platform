"""What the bounce reports of all accounts say about an address. The session needs staff rights."""

from collections.abc import Iterable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.crypto import ContactCipher

RISKY, UNDELIVERABLE = "Risky", "Undeliverable"
# The worse status for each address.
Lower = dict[str, str]

# A report that waits for staff counts as one voice only. A report that staff refused has no voice.
# Two accounts of one user are not independent.
_VOICES = text(
    "SELECT i.digest, count(DISTINCT r.account_id) FILTER (WHERE t.trusted) >= 2"
    "  AND count(DISTINCT r.user_id) FILTER (WHERE t.trusted) >= 2 AS sure"
    " FROM core.bounce_items i JOIN core.bounce_reports r ON r.id = i.report_id,"
    " LATERAL (SELECT r.hold IS NULL OR r.decision = 'approved' AS trusted) t"
    " WHERE i.digest = ANY(CAST(:digests AS bytea[])) AND i.bounced"
    " AND r.decision IS DISTINCT FROM 'refused' GROUP BY i.digest"
)


async def statuses(session: AsyncSession, digests: Iterable[bytes]) -> dict[bytes, str]:
    """One report makes an address Risky. Two independent accounts make it Undeliverable."""
    wanted = list(digests)
    if not wanted:
        return {}
    rows = await session.execute(_VOICES, {"digests": wanted})
    return {row.digest: UNDELIVERABLE if row.sure else RISKY for row in rows}


async def lower(session: AsyncSession, cipher: ContactCipher, addresses: Iterable[str]) -> Lower:
    """The addresses that bounced, with their status."""
    digests = {address: cipher.digest("email", address.lower()) for address in addresses}
    found = await statuses(session, set(digests.values()))
    return {address: found[digest] for address, digest in digests.items() if digest in found}
