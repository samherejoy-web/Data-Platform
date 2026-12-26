"""Makes a safe copy of an XLSX file.

calamine reads a full sheet into memory. It makes a cell for each place between the first and the
last cell, and it copies a shared text for each cell that uses it. So a small file can need all
memory. This module measures each part first. The copy has only the parts that it measured, so
calamine cannot find other data than this module.
"""

import re
import zipfile
from pathlib import Path
from xml.parsers import expat

from prooflead.imports.archives import CHUNK, BadFile, Budget, open_zip, zip_entries

# These limits keep the memory for one sheet below about 400 MB.
MAX_CELLS = 3_000_000
MAX_TEXT = 64 * 2**20
MAX_XML = 256 * 2**20
_MAX_PARTS = 5000
_MAX_DEPTH = 64
_MAX_TOKEN = 4 * 2**20
_READ = 2**16
_CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})", re.ASCII)
_ROWS, _COLUMNS = 1_048_576, 16_384


def _place(reference: str) -> tuple[int, int]:
    match = _CELL.fullmatch(reference)
    if not match:
        raise BadFile("unreadable")
    column = 0
    for letter in match[1]:
        column = column * 26 + ord(letter) - 64
    return int(match[2]), column


class _Part:
    """Measures one XML part."""

    def __init__(self, shared: list[int]) -> None:
        self.shared = shared
        self.is_shared = False
        self._parser = expat.ParserCreate()
        self._parser.buffer_text = True
        self._parser.StartElementHandler = self._start
        self._parser.EndElementHandler = self._end
        self._parser.CharacterDataHandler = self._characters
        self._parser.StartDoctypeDeclHandler = self._doctype
        self._depth = 0
        self._waiting = 0
        self._row = self._column = 0
        self._named: bool | None = None
        self._type: str | None = None
        self._value: list[str] | None = None
        self._text = 0
        self._box: tuple[int, int, int, int] | None = None

    def feed(self, data: bytes, final: bool = False) -> None:
        self._waiting += len(data)
        self._parser.Parse(data, final)
        # A very long tag stays in memory until its end.
        if self._waiting > _MAX_TOKEN:
            raise BadFile("unreadable")

    def _doctype(self, *_: object) -> None:
        raise BadFile("unsafe_archive")

    def _start(self, tag: str, attributes: dict[str, str]) -> None:
        self._waiting = 0
        self._depth += 1
        if self._depth > _MAX_DEPTH:
            raise BadFile("unreadable")
        name = tag.rpartition(":")[2]
        if self._depth == 1:
            self.is_shared = name == "sst"
        if name == "c":
            self._column += 1
            named = "r" in attributes
            if self._named not in (None, named):
                # calamine and this module could then find different places.
                raise BadFile("unreadable")
            self._named = named
            if named:
                self._row, self._column = _place(attributes["r"])
            self._type = attributes.get("t")
        elif name == "row":
            self._row = int(attributes["r"]) if _is_row(attributes) else self._row + 1
            self._column = 0
        elif name in ("v", "is"):
            self._grow()
            self._value = []
        elif name == "si" and self.is_shared:
            self.shared.append(0)
            if len(self.shared) > MAX_CELLS:
                raise BadFile("too_large")

    def _end(self, tag: str) -> None:
        self._waiting = 0
        self._depth -= 1
        if self._value is not None and tag.rpartition(":")[2] == "v":
            if self._type == "s":
                index = "".join(self._value).strip()
                if not re.fullmatch(r"[0-9]{1,9}", index, re.ASCII):
                    raise BadFile("unreadable")
                if int(index) < len(self.shared):
                    self._add_text(self.shared[int(index)])
            self._value = None

    def _characters(self, data: str) -> None:
        self._waiting = 0
        # Space between the elements is not text of a cell, but it is small. MAX_XML limits it.
        if self.is_shared:
            if self.shared:
                self.shared[-1] += len(data)
        elif self._value is not None:
            if len(self._value) < 10:
                self._value.append(data)
            self._add_text(len(data))

    def _add_text(self, size: int) -> None:
        self._text += size
        if self._text > MAX_TEXT:
            raise BadFile("too_large")

    def _grow(self) -> None:
        row, column = self._row, self._column
        if row > _ROWS or column > _COLUMNS:
            raise BadFile("unreadable")
        top, left, bottom, right = self._box or (row, column, row, column)
        self._box = (min(top, row), min(left, column), max(bottom, row), max(right, column))
        top, left, bottom, right = self._box
        if (bottom - top + 1) * (right - left + 1) > MAX_CELLS:
            raise BadFile("too_large")


def _is_row(attributes: dict[str, str]) -> bool:
    if "r" not in attributes:
        return False
    if not re.fullmatch(r"[0-9]{1,7}", attributes["r"], re.ASCII):
        raise BadFile("unreadable")
    return True


def safe_copy(source: Path, target: Path) -> None:
    budget = Budget(MAX_XML)
    # The shared text comes first, because the sheets point to it.
    entries = sorted(
        (
            entry
            for entry in zip_entries(source, _MAX_PARTS)
            if entry.filename.lower().endswith((".xml", ".rels"))
        ),
        key=lambda entry: "sharedstrings" not in entry.filename.lower(),
    )
    shared: list[int] = []
    others = False
    with (
        open_zip(source) as old,
        zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as new,
    ):
        for entry in entries:
            part = _Part(shared)
            before = len(shared)
            with old.open(entry) as reader, new.open(entry.filename, "w") as writer:
                while chunk := reader.read(CHUNK):
                    budget.take(len(chunk))
                    for start in range(0, len(chunk), _READ):
                        part.feed(chunk[start : start + _READ])
                    writer.write(chunk)
                part.feed(b"", final=True)
            if part.is_shared and (others or before):
                raise BadFile("unreadable")
            others = others or not part.is_shared
    if sum(shared) > MAX_TEXT:
        raise BadFile("too_large")
