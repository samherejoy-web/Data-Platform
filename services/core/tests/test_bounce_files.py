"""The reader of bounce reports. Only some 5.1.x codes are hard bounces."""

import io
import zipfile
from pathlib import Path

import pytest

from prooflead.bounces import parse
from prooflead.bounces.models import FileKind, Why
from prooflead.imports.readers import BadFile

DSN = b"""From: MAILER-DAEMON@mx.example
Subject: Undelivered Mail
Content-Type: multipart/report; report-type=delivery-status; boundary="b"

--b
Content-Type: text/plain

Sorry.
--b
Content-Type: message/delivery-status

Reporting-MTA: dns; mx.example

Final-Recipient: rfc822; Asha.Rao@acme.example
Action: failed
Status: 5.1.1
Diagnostic-Code: smtp; 550 5.1.1 User unknown

Original-Recipient: rfc822;ravi@beta.example
Final-Recipient: rfc822; other@beta.example
Action: delayed
Status: 5.1.1

--b--
"""


def read(tmp_path: Path, data: bytes | str, kind: FileKind = FileKind.csv) -> list[parse.Line]:
    path = tmp_path / "report"
    path.write_bytes(data.encode() if isinstance(data, str) else data)
    return parse.read_report(path, kind)


@pytest.mark.parametrize(
    ("code", "why"),
    [
        ("5.1.1", None),
        ("5.1.10", None),
        ("5.1.2", None),
        ("550 5.1.1 User unknown", None),
        ("550-5.1.1 The account does not exist. 550 5.1.1 Read more.", None),
        ("5.0.0 smtp; 550 5.1.1 No such user", None),
        ("5.1.8", Why.other_code),  # The address of the sender is bad.
        ("5.1.0", Why.other_code),
        ("5.0.0", Why.other_code),
        ("5.4.4", Why.other_code),
        ("5.7.26", Why.blocked),
        ("550 5.1.1 rejected 5.7.1", Why.blocked),
        ("5.2.2", Why.mailbox_full),
        ("4.4.3", Why.soft_bounce),
        ("421 Try again", Why.soft_bounce),
        ("2.0.0", Why.not_a_bounce),
        ("550", Why.no_code),
        ("Host 5.1.1.7 refused", Why.no_code),
        ("", Why.no_code),
    ],
)
def test_only_a_missing_mailbox_or_domain_is_a_hard_bounce(
    tmp_path: Path, code: str, why: Why | None
) -> None:
    [line] = read(tmp_path, f'Email,Reason\nasha@acme.example,"{code}"\n')
    assert line == parse.Line(2, "asha@acme.example", why)


@pytest.mark.parametrize(
    ("event", "why"),
    [
        ("hard bounce", None),
        ("Undelivered", None),
        ("Spam complaint", Why.not_a_bounce),
        ("unsubscribed", Why.not_a_bounce),
        ("Out of office", Why.not_a_bounce),
        ("auto-reply", Why.not_a_bounce),
        ("delivered", Why.not_a_bounce),
        ("Soft bounce", Why.soft_bounce),
        ("blocked", Why.blocked),
    ],
)
def test_the_event_of_a_row_counts_too(tmp_path: Path, event: str, why: Why | None) -> None:
    [line] = read(tmp_path, f"event;recipient;status\n{event};asha@acme.example;5.1.1\n")
    assert line.why == why


def test_a_bad_line_does_not_stop_the_good_lines(tmp_path: Path) -> None:
    text = (
        "Recipient,SMTP Code\nasha@acme.example,5.1.1\n"
        "=HYPERLINK(1),5.1.1\n,5.1.1\nb@acme.example,5.1.1,extra\nRavi <ravi@beta.example>,5.1.1\n"
    )
    assert read(tmp_path, text.encode("utf-16")) == [
        (2, "asha@acme.example", None),
        (3, None, Why.bad_address),
        (4, None, Why.bad_address),
        (5, None, Why.bad_line),
        (6, "ravi@beta.example", None),
    ]


def test_a_delivery_status_message(tmp_path: Path) -> None:
    assert read(tmp_path, DSN, FileKind.eml) == [
        (1, "Asha.Rao@acme.example", None),
        (2, "ravi@beta.example", Why.soft_bounce),
    ]


@pytest.mark.parametrize(
    ("data", "kind", "code"),
    [
        (b"", FileKind.csv, "empty"),
        (b"\x00\x01\x02binary", FileKind.csv, "unreadable"),
        (b"Name,Code\nAsha,5.1.1\n", FileKind.csv, "no_address_column"),
        (b"Email,Name\na@acme.example,Asha\n", FileKind.csv, "no_code_column"),
        (b"Subject: Out of office\n\nI am away.\n", FileKind.eml, "no_bounce"),
        (b"not a workbook", FileKind.xlsx, "unreadable"),
    ],
)
def test_a_file_that_is_no_report(tmp_path: Path, data: bytes, kind: FileKind, code: str) -> None:
    with pytest.raises(BadFile) as error:
        read(tmp_path, data, kind)
    assert error.value.code == code


def test_the_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parse, "MAX_LINES", 2)
    good = "email,code\n" + "a@acme.example,5.1.1\n" * 2
    assert len(read(tmp_path, good)) == 2
    with pytest.raises(BadFile, match="too_many_lines"):
        read(tmp_path, good + "a@acme.example,5.1.1\n")


def test_deep_messages_and_large_archives_stop(tmp_path: Path) -> None:
    deep = b"Content-Type: message/rfc822\n\n" * 20_000
    with pytest.raises(BadFile):
        read(tmp_path, deep, FileKind.eml)
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", b" " * 60_000_000)
    with pytest.raises(BadFile):
        read(tmp_path, packed.getvalue(), FileKind.xlsx)
