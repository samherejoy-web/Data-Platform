"""Reads an uploaded file as tables of raw rows.

`open_tables` reads each text file one time from start to end, before the first row. So a file
that is too large, broken or in an unknown encoding stops here, and not in the middle of an import.
Text and Parquet files stream. An XLSX sheet goes to memory, so `workbook.py` limits it.
"""

import codecs
import csv
import datetime
import io
import json
import math
import re
from collections.abc import Callable, Generator, Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import Any

import polars as pl
from charset_normalizer import from_bytes
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from python_calamine import CalamineWorkbook, SheetTypeEnum, load_workbook

from prooflead.fields.models import clean_text
from prooflead.imports.archives import (
    CHUNK,
    BadFile,
    Budget,
    Opener,
    WorkFolder,
    copy,
    guard,
    gunzip,
    zip_entries,
    zip_member,
)
from prooflead.imports.workbook import safe_copy

__all__ = ["BadFile", "Limits", "Row", "Table", "open_tables"]

# polars needs memory for one row group, and the file selects its size.
MAX_PARQUET = 256 * 2**20
_MAX_RECORD = 4_000_000
_MAX_MANIFEST = 4 * 2**20
_SAMPLE = 2**16
_TEXT = (".csv", ".tsv", ".txt")
_NOT_TEXT = (b"PK\x03\x04", b"PK\x05\x06", b"\x1f\x8b", b"PAR1", b"\xd0\xcf\x11\xe0", b"%PDF-")
_OLD_WORD = re.compile(rb"[^\s,;|\"]*[\x80-\xff][^\s,;|\"]*")
_OLD_ENCODINGS = [
    *("cp1252", "cp1250", "cp1251", "cp1253", "cp1254", "cp1255", "cp1256", "cp874"),
    *("shift_jis", "gb18030", "big5", "euc_kr"),
]


@dataclass(frozen=True)
class Limits:
    columns: int = 500
    cell_chars: int = 32_000
    total_bytes: int = 20 * 1024**3
    entries: int = 1000


@dataclass(frozen=True)
class Row:
    """The number is the row in the file, as a spreadsheet shows it. The header is usually row 1.

    A row with an error has only empty values. The errors are: cell_count, cell_too_long,
    row_too_long, open_quote and bad_text.
    """

    number: int
    values: list[str | None]
    error: str | None = None


@dataclass(frozen=True)
class Table:
    name: str
    headers: list[str]
    # Each call starts again at the first row. Empty rows are not in the result.
    rows: Callable[[], Iterator[Row]]


_Record = tuple[int, list[str], str | None]
_Records = Generator[_Record]


@dataclass(frozen=True)
class _Upload:
    path: Path
    limits: Limits
    budget: Budget
    folder: WorkFolder


def open_tables(path: Path, filename: str, limits: Limits = Limits()) -> list[Table]:
    """The file must stay in its place while the tables are in use."""
    name = clean_text(PurePosixPath(filename.replace("\\", "/")).name)
    if not path.stat().st_size:
        raise BadFile("empty")
    upload = _Upload(path, limits, Budget(limits.total_bytes), WorkFolder(path))
    try:
        with guard():
            if name.lower().endswith(".zip"):
                tables = _zip_tables(upload)
            else:
                tables = _file_tables(upload, name, path)
        if not tables:
            raise BadFile("empty")
    except BaseException:
        upload.folder.remove()
        raise
    # A batch finds its table by the name, so each name is different.
    used: set[str] = set()
    for index, table in enumerate(tables):
        name, number = table.name, 2
        while name in used:
            name, number = f"{table.name} ({number})", number + 1
        used.add(name)
        tables[index] = replace(table, name=name)
    return tables


def _zip_tables(upload: _Upload) -> list[Table]:
    entries = zip_entries(upload.path, upload.limits.entries)
    # A size in this list is a promise of the file. zipfile stops at it.
    if sum(entry.file_size for entry in entries) > upload.limits.total_bytes:
        raise BadFile("too_large")
    names = [entry.filename for entry in entries]
    if "manifest.json" in names:
        return _connector_tables(upload, set(names))
    tables = []
    for name in names:
        # Files that macOS adds.
        if not name.startswith("__MACOSX/") and not name.endswith(".DS_Store"):
            tables += _file_tables(upload, name)
    return tables


def _file_tables(upload: _Upload, name: str, file: Path | None = None) -> list[Table]:
    """The tables of one file. Without a path, the name is an entry of the zip file."""
    in_zip = file is None
    opener: Opener = zip_member(upload.path, name) if in_zip else lambda: upload.path.open("rb")
    if name.lower().endswith(".gz"):
        name, opener, file = name[:-3], gunzip(opener), None
        if name.lower().endswith(".gz"):
            raise BadFile("unsafe_archive")
    kind = PurePosixPath(name.lower()).suffix
    if kind == ".zip":
        raise BadFile("unsafe_archive")
    if kind in (".mdb", ".accdb"):
        raise BadFile("access_file")
    if kind in _TEXT:
        return [_text_table(upload, opener, clean_text(name))]
    if kind not in (".xlsx", ".parquet"):
        raise BadFile("unreadable")
    if file is None:
        file = upload.folder.file(kind)
        copy(opener, file, upload.budget)
        if not file.stat().st_size:
            raise BadFile("empty")
    if kind == ".parquet":
        return [_parquet_table(upload, file, clean_text(name))]
    return _workbook_tables(upload, file, f"{name}/" if in_zip else "")


# Rows


def _headers(cells: Iterable[str], limits: Limits) -> list[str]:
    headers = [clean_text(cell) for cell in cells]
    if len(headers) > limits.columns:
        raise BadFile("too_many_columns")
    return headers


def _rows(records: Iterable[_Record], width: int, limits: Limits) -> Iterator[Row]:
    for number, cells, error in records:
        if not error:
            if any(cell and not cell.isspace() for cell in cells[width:]):
                error = "cell_count"
            elif any(len(cell) > limits.cell_chars for cell in cells):
                error = "cell_too_long"
        if error:
            yield Row(number, [None] * width, error)
            continue
        values = [cell if cell and not cell.isspace() else None for cell in cells[:width]]
        if any(value is not None for value in values):
            yield Row(number, values + [None] * (width - len(values)))


# Text files


@dataclass(frozen=True)
class _Format:
    encoding: str
    delimiter: str
    # Some bytes do not fit the encoding. The rows that have them get an error.
    broken: bool


class _TooLong(Exception):
    pass


class _Lines:
    """The lines for the csv module, with a limit for one record. A text can have no line break."""

    def __init__(self, text: io.TextIOBase) -> None:
        self._text = text
        self._used = 0
        self.cut = False

    def __iter__(self) -> Iterator[str]:
        return self

    def __next__(self) -> str:
        line = self._text.readline(_MAX_RECORD + 1)
        if not line:
            # The file ends inside a record, so a quote is open.
            self.cut = self._used > 0
            raise StopIteration
        self._used += len(line)
        if self._used > _MAX_RECORD:
            while line and not line.endswith(("\n", "\r")):
                line = self._text.readline(CHUNK)
            raise _TooLong
        return line

    def next_record(self) -> None:
        self._used = 0


def _records(text: io.TextIOBase, delimiter: str, broken: bool = False) -> _Records:
    lines = _Lines(text)
    reader = csv.reader(lines, delimiter=delimiter, skipinitialspace=True)
    number = 0
    while True:
        number += 1
        lines.next_record()
        try:
            cells = next(reader)
        except StopIteration:
            return
        except _TooLong:
            yield number, [], "row_too_long"
        except csv.Error:
            # The csv module has a limit of 131,072 characters for one cell.
            yield number, [], "cell_too_long"
        else:
            bad = broken and any("\ufffd" in cell for cell in cells)
            yield number, cells, "open_quote" if lines.cut else "bad_text" if bad else None


def _read_text(opener: Opener, form: _Format) -> _Records:
    with (
        guard(),
        opener() as raw,
        io.BufferedReader(raw, CHUNK) as buffered,  # type: ignore[type-var]
        io.TextIOWrapper(buffered, form.encoding, errors="replace", newline="") as text,
    ):
        yield from _records(text, form.delimiter, form.broken)


def _text_table(upload: _Upload, opener: Opener, name: str) -> Table:
    form = _survey(opener, upload.budget)
    with closing(_read_text(opener, form)) as records:
        headers = _headers(_header_cells(records), upload.limits)

    def rows() -> Iterator[Row]:
        with closing(_read_text(opener, form)) as records:
            _header_cells(records)
            yield from _rows(records, len(headers), upload.limits)

    return Table(name, headers, rows)


def _header_cells(records: _Records) -> list[str]:
    """The header is the first row with a value."""
    for _, cells, error in records:
        if error:
            raise BadFile("unreadable")
        if any(map(clean_text, cells)):
            return cells
    raise BadFile("empty")


def _survey(opener: Opener, budget: Budget) -> _Format:
    """Reads the full file. It counts the bytes and finds the encoding and the separator."""
    decoder = codecs.getincrementaldecoder("utf-8")("surrogateescape")
    good = bad = 0
    head = words = b""
    with opener() as file:
        while chunk := file.read(CHUNK):
            budget.take(len(chunk))
            if len(head) < _SAMPLE:
                head += chunk[: _SAMPLE - len(head)]
            if chunk.isascii() and not decoder.getstate()[0]:
                continue
            decoded = decoder.decode(chunk)
            wrong = len(re.findall("[\udc80-\udcff]", decoded))
            bad += wrong
            good += len(re.findall("[^\0-\x7f]", decoded)) - wrong
            if wrong and len(words) < _SAMPLE:
                found = _OLD_WORD.findall(chunk)
                words += b" ".join(found)[:_SAMPLE] + b" "
    bad += len(decoder.getstate()[0])

    encoding = _unicode(head)
    broken = bool(encoding)
    if not encoding:
        if head.startswith(_NOT_TEXT) or b"\0" in head:
            raise BadFile("unreadable")
        # A text in an old encoding almost never has correct UTF-8 characters.
        encoding = "utf-8-sig" if not bad or good > bad else _old_encoding(words)
        broken = bad > 0
    sample = head.decode(encoding, errors="replace")
    if len(re.findall("[\0-\x08\x0e-\x1f]", sample)) * 100 > len(sample):
        raise BadFile("unreadable")
    return _Format(encoding, _delimiter(sample, len(head) == _SAMPLE), broken)


def _unicode(head: bytes) -> str | None:
    if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    # Without a mark at the start: each second byte of a Latin header is zero.
    if len(head) >= 4 and not any(head[1:8:2]) and all(head[0:8:2]):
        return "utf-16-le"
    if len(head) >= 4 and not any(head[0:8:2]) and all(head[1:8:2]):
        return "utf-16-be"
    return None


def _old_encoding(words: bytes) -> str:
    # A Western word almost never has two letters with accents together. For these files, a guess
    # by charset-normalizer is not safe, because it confuses short Western words.
    found = words.split()
    if 2 * sum(bool(re.search(rb"[\x80-\xff]{2}", word)) for word in found) > len(found):
        best = from_bytes(words, cp_isolation=_OLD_ENCODINGS).best()
        if best:
            return best.encoding
    return "cp1252"


def _delimiter(sample: str, cut: bool) -> str:
    """The separator that gives the most rows with the same length as the header."""
    best, best_score = ",", (0.0, 1)
    # A comma is common in values, so it is last.
    for delimiter in "\t|;,":
        records = _records(io.StringIO(sample, newline=""), delimiter)
        sizes = [len(cells) for _, cells, error in records if any(cells) and not error]
        if cut and len(sizes) > 2:
            sizes.pop()  # The sample can stop in the middle of this row.
        if sizes and sizes[0] > 1:
            same = sum(size == sizes[0] for size in sizes) / len(sizes)
            score = (round(same, 1), sizes[0])
            if score > best_score:
                best, best_score = delimiter, score
    return best


# Workbooks


def _workbook_tables(upload: _Upload, source: Path, prefix: str) -> list[Table]:
    file = upload.folder.file(".xlsx")
    safe_copy(source, file)
    tables = []
    with load_workbook(file) as book:
        for index, sheet in enumerate(book.sheets_metadata):
            if sheet.typ != SheetTypeEnum.WorkSheet:
                continue
            with closing(_sheet_records(book, index)) as records:
                cells = next((cells for _, cells, _ in records if any(cells)), None)
            if cells:
                name = clean_text(prefix + sheet.name)
                headers = _headers(cells, upload.limits)
                tables.append(_sheet_table(upload, file, index, name, headers))
    return tables


def _sheet_table(upload: _Upload, file: Path, index: int, name: str, headers: list[str]) -> Table:
    def rows() -> Iterator[Row]:
        with guard(), load_workbook(file) as book, closing(_sheet_records(book, index)) as records:
            _header_cells(records)
            # The use of `upload` keeps the work folder.
            yield from _rows(records, len(headers), upload.limits)

    return Table(name, headers, rows)


def _sheet_records(book: CalamineWorkbook, index: int) -> _Records:
    # The iterator gives the empty rows before the first cell too, so the number is correct.
    for number, cells in enumerate(book.get_sheet_by_index(index).iter_rows(), 1):
        yield number, [_as_text(cell) for cell in cells], None


# Parquet


def _parquet_table(upload: _Upload, file: Path, name: str) -> Table:
    if file.stat().st_size > MAX_PARQUET:
        raise BadFile("too_large")
    with file.open("rb") as start:
        if start.read(4) != b"PAR1":
            raise BadFile("unreadable")

    def scan() -> pl.LazyFrame:
        return pl.scan_parquet(file, glob=False, hive_partitioning=False, cache=False)

    headers = _headers(scan().collect_schema().names(), upload.limits)

    def records() -> _Records:
        budget = Budget(upload.limits.total_bytes)
        number = 1
        for frame in scan().collect_batches(chunk_size=1000):
            for row in frame.iter_rows():
                number += 1
                cells = [_as_text(cell) for cell in row]
                # A small file can hold the same value very many times.
                budget.take(sum(map(len, cells)))
                yield number, cells, None

    def rows() -> Iterator[Row]:
        with guard():
            # The use of `upload` keeps the work folder.
            yield from _rows(records(), len(headers), upload.limits)

    return Table(name, headers, rows)


def _as_text(value: Any) -> str:
    """One text form for the same value from each format."""
    match value:
        case None:
            return ""
        case str():
            return value
        case bool():
            return "true" if value else "false"
        case float() | Decimal():
            if not math.isfinite(value):
                return ""
            text = format(value if isinstance(value, Decimal) else Decimal(repr(value)), "f")
            text = text.rstrip("0").rstrip(".") if "." in text else text
            return "0" if text == "-0" else text
        case datetime.datetime():
            if value.time() == datetime.time() and value.tzinfo is None:
                return value.date().isoformat()
            return value.isoformat(" ")
        case datetime.date() | datetime.time():
            return value.isoformat()
        case bytes():
            return value.decode("utf-8", errors="replace")
        case list():
            return ";".join(map(_as_text, value))
        case dict():
            return json.dumps(value, default=_as_text, ensure_ascii=False)
    return str(value)


# Files from the connector


class _Column(BaseModel):
    name: str
    type: str


class _Source(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    parts: list[str]
    rows: int = Field(ge=0)
    columns: list[_Column] = Field(min_length=1)


class _Manifest(BaseModel):
    model_config = ConfigDict(strict=True)

    format: int = Field(ge=1, le=1)
    tables: list[_Source]


def _connector_tables(upload: _Upload, names: set[str]) -> list[Table]:
    with zip_member(upload.path, "manifest.json")() as file:
        data = file.read(_MAX_MANIFEST + 1)
    if len(data) > _MAX_MANIFEST:
        raise BadFile("too_large")
    try:
        manifest = _Manifest.model_validate_json(data)
    except ValidationError:
        raise BadFile("unreadable") from None
    parts = [part for source in manifest.tables for part in source.parts]
    titles = {source.name for source in manifest.tables}
    if (
        len(set(parts)) < len(parts)
        or not set(parts) <= names
        or not all(part.endswith(".csv.gz") for part in parts)
        or len(titles) < len(manifest.tables)
    ):
        raise BadFile("unreadable")
    return [_connector_table(upload, source) for source in manifest.tables]


def _connector_table(upload: _Upload, source: _Source) -> Table:
    headers = _headers([column.name for column in source.columns], upload.limits)
    form = _Format("utf-8-sig", ",", broken=True)
    openers = [gunzip(zip_member(upload.path, part)) for part in source.parts]
    for opener in openers:
        with opener() as file:
            while chunk := file.read(CHUNK):
                upload.budget.take(len(chunk))
        with closing(_read_text(opener, form)) as part:
            _, cells, error = next(part, (0, [], None))
        if error or _headers(cells, upload.limits) != headers:
            raise BadFile("unreadable")

    def records() -> _Records:
        last = 1
        for opener in openers:
            with closing(_read_text(opener, form)) as part:
                next(part, None)
                number = last
                for number, cells, error in part:
                    number += last - 1
                    yield number, cells, error
                last = number

    def rows() -> Iterator[Row]:
        yield from _rows(records(), len(headers), upload.limits)

    return Table(clean_text(source.name), headers, rows)
