"""Makes the file of an export. A spreadsheet program must show each text as a text."""

import csv
import io
import json
import re
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell

from prooflead.exports.models import Format

MEDIA = {
    Format.csv: "text/csv; charset=utf-8",
    Format.xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    Format.json: "application/json",
}
# A spreadsheet program reads a cell with one of these first characters as a formula.
_FORMULA = ("=", "+", "-", "@", "\t", "\r", "\n", "\uff1d", "\uff0b", "\uff0d", "\uff20")
# XML permits no other control characters.
_NOT_IN_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_LONGEST_CELL = 32_767
_TIME = re.compile(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z")

Row = Mapping[str, Any]


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list):
        return "; ".join(str(item) for item in value)
    return str(value)


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    text = _text(value)
    # A number is not a formula, but a text such as a phone number can be one.
    if isinstance(value, int | float) or not text.lstrip(" ").startswith(_FORMULA):
        return text
    return f"'{text}"


def _csv(keys: Sequence[str], labels: Sequence[str], rows: Iterable[Row]) -> bytes:
    out = io.StringIO(newline="")
    # Some versions of Excel start a new cell at a semicolon, and quotes stop this.
    writer = csv.writer(out, lineterminator="\r\n", quoting=csv.QUOTE_ALL)
    writer.writerow([_csv_cell(label) for label in labels])
    for row in rows:
        writer.writerow([_csv_cell(row.get(key)) for key in keys])
    # Without the mark, Excel reads the file with an old character set.
    return b"\xef\xbb\xbf" + out.getvalue().encode()


def _xlsx(keys: Sequence[str], labels: Sequence[str], rows: Iterable[Row]) -> bytes:
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Export")
    sheet.freeze_panes = "A2"

    def cell(value: Any) -> Any:
        if value is None or (isinstance(value, int | float) and not isinstance(value, bool)):
            return value
        text = _NOT_IN_XML.sub("", _text(value))[:_LONGEST_CELL]
        made = WriteOnlyCell(sheet, value=text)
        made.data_type = "s"  # Also a text that starts with "=" is a text.
        return made

    sheet.append([cell(label) for label in labels])
    for row in rows:
        sheet.append([cell(row.get(key)) for key in keys])
    out = io.BytesIO()
    book.save(out)
    return _without_time(out)


def _without_time(book: io.BytesIO) -> bytes:
    """The same rows give the same bytes, so the hash in the receipt is always correct."""
    out = io.BytesIO()
    with zipfile.ZipFile(book) as old, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as new:
        for name in old.namelist():
            data = old.read(name)
            if name == "docProps/core.xml":
                data = _TIME.sub(b"2000-01-01T00:00:00Z", data)
            entry = zipfile.ZipInfo(name)  # Its time is 1980-01-01.
            entry.compress_type = zipfile.ZIP_DEFLATED
            new.writestr(entry, data)
    return out.getvalue()


def _json(keys: Sequence[str], rows: Iterable[Row]) -> bytes:
    found = [{key: row.get(key) for key in keys} for row in rows]
    return json.dumps(found, ensure_ascii=False, indent=1).encode()


def make_file(form: Format, columns: Sequence[tuple[str, str]], rows: Iterable[Row]) -> bytes:
    """`columns` has the key and the label of each column."""
    keys = [key for key, _ in columns]
    labels = [label for _, label in columns]
    if form == Format.csv:
        return _csv(keys, labels, rows)
    if form == Format.xlsx:
        return _xlsx(keys, labels, rows)
    return _json(keys, rows)
