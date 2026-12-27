"""Reads a bounce report: a table from a sending tool, or a message of a mail server.

A report is hostile input. The table reader of the imports has the limits for it. A cell is only
text here, so a formula never runs. No error and no log shows a value of the file.
"""

import re
from collections.abc import Iterable, Iterator
from email import message_from_bytes
from email.message import Message
from pathlib import Path
from typing import NamedTuple

from prooflead.bounces.models import FileKind, Why
from prooflead.imports.normalise import email_address
from prooflead.imports.readers import BadFile, Limits, Table, open_tables

MAX_LINES = 50_000
_LIMITS = Limits(columns=200, total_bytes=50 * 1024 * 1024)

_ADDRESS = frozenset(
    ("email", "email address", "e mail", "recipient", "recipient email", "recipient address",
     "email recipient", "to", "to address", "to email", "address", "rcpt", "rcpt to",
     "final recipient", "original recipient", "bounced email", "bounced address", "contact email")
)  # fmt: skip
# A column can have a code, the words of the server, or both.
_CODE = frozenset(
    ("code", "status", "status code", "smtp code", "smtp status", "smtp status code", "dsn",
     "dsn code", "dsn status", "enhanced code", "enhanced status", "enhanced status code",
     "bounce code", "error code", "reason", "bounce reason", "error", "error message", "message",
     "response", "smtp response", "server response", "diagnostic", "diagnostic code", "details",
     "description", "bounce message")
)  # fmt: skip
_EVENT = frozenset(
    ("event", "event type", "type", "bounce type", "classification", "bounce classification",
     "category", "status", "result")
)  # fmt: skip

# The mailbox is missing, the domain is missing, the address is no address, the mailbox moved,
# the domain takes no mail. Other 5.1.x codes are about the sender or are not clear.
_HARD = frozenset(("5.1.1", "5.1.2", "5.1.3", "5.1.6", "5.1.10"))
# Not a part of a longer number, such as an IP address.
_ENHANCED = re.compile(r"(?<![\d.])[245]\.\d{1,3}\.\d{1,3}(?!\.?\d)", re.ASCII)
_BASIC_SOFT = re.compile(r"\s*4\d\d\b", re.ASCII)
_NO_BOUNCE = re.compile(
    r"complain|spam.?report|unsub|auto.?(repl|respon|submit)|out.of.(the.)?office|vacation"
    r"|^\s*(deliver|open|click|sent|processed|success)",
    re.IGNORECASE,
)
_SOFT = re.compile(r"\bsoft|transient|temporar|deferr?|delay", re.IGNORECASE)
_BLOCK = re.compile(r"\bblock|reputation|policy", re.IGNORECASE)


class Line(NamedTuple):
    number: int
    address: str | None
    # None: a hard bounce.
    why: Why | None


def _judge(codes: Iterable[str], events: Iterable[str]) -> Why | None:
    """The one word that stops a return is sufficient, also next to a good code."""
    texts, words = list(codes), list(events)
    if any(map(_NO_BOUNCE.search, words)):
        return Why.not_a_bounce
    found = {code for item in texts for code in _ENHANCED.findall(item)}
    if any(code[0] == "4" for code in found) or any(map(_BASIC_SOFT.match, texts)):
        return Why.soft_bounce
    if any(map(_SOFT.search, words)):
        return Why.soft_bounce
    if any(code.startswith("5.7.") for code in found) or any(map(_BLOCK.search, words)):
        return Why.blocked
    if "5.2.2" in found:
        return Why.mailbox_full
    # Some tools write 5.0.0 next to the real code.
    if clear := found - {"5.0.0"}:
        if clear <= _HARD:
            return None
        only_good = all(code[0] == "2" for code in clear)
        return Why.not_a_bounce if only_good else Why.other_code
    return Why.other_code if found else Why.no_code


def _table_lines(tables: Iterable[Table]) -> Iterator[Line]:
    fault = "empty"
    for table in tables:
        names = [" ".join(re.findall(r"[a-z]+", header.lower())) for header in table.headers]
        address = next((n for n, name in enumerate(names) if name in _ADDRESS), None)
        codes = [n for n, name in enumerate(names) if name in _CODE]
        events = [n for n, name in enumerate(names) if name in _EVENT]
        if address is None:
            fault = "no_address_column"
            continue
        if not codes:
            raise BadFile("no_code_column")
        for row in table.rows():
            if row.error:
                yield Line(row.number, None, Why.bad_line)
                continue
            found = email_address(row.values[address] or "")
            why = _judge(
                (row.values[n] or "" for n in codes), (row.values[n] or "" for n in events)
            )
            yield Line(row.number, found, why if found else Why.bad_address)
        return
    raise BadFile(fault)


def _message_lines(data: bytes) -> Iterator[Line]:
    number = 0
    for part in message_from_bytes(data).walk():
        blocks = part.get_payload()
        if part.get_content_type() != "message/delivery-status" or not isinstance(blocks, list):
            continue
        for block in blocks:
            # The first block is about the message and has no recipient.
            if isinstance(block, Message) and "Final-Recipient" in block:
                number += 1
                yield _recipient(number, block)
    if not number:
        raise BadFile("no_bounce")


def _recipient(number: int, block: Message) -> Line:
    # The original recipient is the address that the user sent to. A forward can change the final.
    value = str(block["Original-Recipient"] or block["Final-Recipient"])
    found = email_address(value.rpartition(";")[2])
    if found is None:
        return Line(number, None, Why.bad_address)
    codes = [str(block[name] or "") for name in ("Status", "Diagnostic-Code")]
    action = str(block["Action"] or "").strip().lower()
    if action == "delayed":
        return Line(number, found, Why.soft_bounce)
    if action != "failed":
        return Line(number, found, Why.not_a_bounce)
    return Line(number, found, _judge(codes, ()))


def _limited(lines: Iterable[Line]) -> list[Line]:
    found: list[Line] = []
    for line in lines:
        if len(found) == MAX_LINES:
            raise BadFile("too_many_lines")
        found.append(line)
    return found


def read_report(path: Path, kind: FileKind) -> list[Line]:
    """All lines of the report, or BadFile."""
    if kind != FileKind.eml:
        return _limited(_table_lines(open_tables(path, f"report.{kind}", _LIMITS)))
    try:
        return _limited(_message_lines(path.read_bytes()))
    except BadFile:
        raise
    except Exception:
        # The parser of Python has no list of its errors, and their text can show the content.
        raise BadFile("unreadable") from None
