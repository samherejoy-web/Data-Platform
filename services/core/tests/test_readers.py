"""Uploaded files are hostile input. No error can show the content of a cell."""

import datetime
import gzip
import io
import json
import struct
import subprocess
import sys
import zipfile
from decimal import Decimal
from pathlib import Path

import polars as pl
import pytest

from prooflead.imports import archives, workbook
from prooflead.imports.readers import BadFile, Limits, Row, Table, open_tables

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"


def read(tmp_path: Path, name: str, data: bytes, limits: Limits | None = None) -> list[Table]:
    path = tmp_path / "upload"
    path.write_bytes(data)
    return open_tables(path, name, limits or Limits())


def one(tmp_path: Path, name: str, data: bytes, limits: Limits | None = None) -> Table:
    (table,) = read(tmp_path, name, data, limits)
    return table


def values(table: Table) -> list[list[str | None]]:
    return [row.values for row in table.rows()]


def assert_bad(
    code: str, tmp_path: Path, name: str, data: bytes, limits: Limits | None = None
) -> None:
    with pytest.raises(BadFile) as caught:
        for table in read(tmp_path, name, data, limits):
            for _ in table.rows():
                pass
    assert caught.value.code == code
    assert str(caught.value) == code
    # Only the uploaded file stays.
    assert [path.name for path in tmp_path.iterdir()] == ["upload"]


def zipped(files: dict[str, bytes], method: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", method) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def book(sheets: dict[str, str], shared: str = "", extra: dict[str, bytes] | None = None) -> bytes:
    """A small workbook. Style 1 is a date."""
    names = list(sheets)
    entries = "".join(
        f'<sheet name="{name}" sheetId="{n}" r:id="rId{n}"/>' for n, name in enumerate(names, 1)
    )
    links = "".join(
        f'<Relationship Id="rId{n}" Type="{OFFICE}/worksheet" Target="worksheets/sheet{n}.xml"/>'
        for n in range(1, len(names) + 1)
    )
    styles = (
        f'<styleSheet xmlns="{MAIN}"><cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="14"/>'
        "</cellXfs></styleSheet>"
    )
    files = {
        "_rels/.rels": f'<Relationships xmlns="{PACKAGE}"><Relationship Id="rId1"'
        f' Type="{OFFICE}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<workbook xmlns="{MAIN}" xmlns:r="{OFFICE}"><sheets>{entries}'
        "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{PACKAGE}">{links}'
        f'<Relationship Id="rId98" Type="{OFFICE}/styles" Target="styles.xml"/>'
        f'<Relationship Id="rId99" Type="{OFFICE}/sharedStrings" Target="sharedStrings.xml"/>'
        "</Relationships>",
        "xl/styles.xml": styles,
        "xl/sharedStrings.xml": f'<sst xmlns="{MAIN}">{shared}</sst>',
    }
    for n, name in enumerate(names, 1):
        files[f"xl/worksheets/sheet{n}.xml"] = (
            f'<worksheet xmlns="{MAIN}"><sheetData>{sheets[name]}</sheetData></worksheet>'
        )
    return zipped({name: text.encode() for name, text in files.items()} | (extra or {}))


def text_cell(text: str) -> str:
    return f'<c t="inlineStr"><is><t>{text}</t></is></c>'


# Text files


@pytest.mark.parametrize("separator", [",", ";", "\t", "|"])
def test_each_separator_is_found(tmp_path: Path, separator: str) -> None:
    lines = [["Name", "Title", "Note"], ["Asha", "Head", "a"], ["Ravi", "", "1.5"]]
    data = "\n".join(separator.join(line) for line in lines).encode()
    table = one(tmp_path, "contacts.txt", data)
    assert (table.name, table.headers) == ("contacts.txt", lines[0])
    assert list(table.rows()) == [
        Row(2, ["Asha", "Head", "a"], None),
        Row(3, ["Ravi", None, "1.5"], None),
    ]


def test_a_separator_inside_the_values_is_not_the_separator(tmp_path: Path) -> None:
    table = one(tmp_path, "a.csv", b"Name;Revenue, USD\nA;1,5\nB;2,5\nC;3\n")
    assert table.headers == ["Name", "Revenue, USD"]
    assert values(table) == [["A", "1,5"], ["B", "2,5"], ["C", "3"]]


@pytest.mark.parametrize(
    "encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "cp1252"]
)
def test_each_encoding_is_found(tmp_path: Path, encoding: str) -> None:
    table = one(tmp_path, "a.csv", "Name,City\nJosé Muñoz,Zürich\nAnn,Köln\n".encode(encoding))
    assert table.headers == ["Name", "City"]
    assert values(table) == [["José Muñoz", "Zürich"], ["Ann", "Köln"]]


@pytest.mark.parametrize(
    ("encoding", "name"), [("cp1251", "Иванов Пётр Сергеевич"), ("shift_jis", "山田太郎 東京本社")]
)
def test_an_old_encoding_of_a_different_script_is_found(
    tmp_path: Path, encoding: str, name: str
) -> None:
    table = one(
        tmp_path, "a.csv", ("Name,Mail\n" + f"{name},a@acme.example\n" * 9).encode(encoding)
    )
    assert values(table)[0] == [name, "a@acme.example"]


def test_the_encoding_is_correct_when_the_first_accent_comes_late(tmp_path: Path) -> None:
    data = b"Name\n" + b"Ann\n" * 200_000 + "José\n".encode("cp1252")
    assert values(one(tmp_path, "a.csv", data))[-1] == ["José"]


def test_one_bad_byte_does_not_change_the_encoding_of_the_file(tmp_path: Path) -> None:
    data = "Name\nJosé\nMuñoz\nZoë\n".encode() + b"Bad\xff\nAnn\n"
    rows = list(one(tmp_path, "a.csv", data).rows())
    assert [row.values for row in rows] == [["José"], ["Muñoz"], ["Zoë"], [None], ["Ann"]]
    assert [row.error for row in rows] == [None, None, None, "bad_text", None]


def test_a_quoted_line_break_stays_in_the_cell(tmp_path: Path) -> None:
    table = one(tmp_path, "a.csv", b'A,B\r\n"one\r\ntwo, ""x""",2\r\n3,4\r\n')
    assert values(table) == [['one\r\ntwo, "x"', "2"], ["3", "4"]]


def test_a_row_with_an_incorrect_length(tmp_path: Path) -> None:
    rows = list(one(tmp_path, "a.csv", b"A,B\n1,2,3\n4\n5,6,,\n\n,\n7,8\n").rows())
    assert rows == [
        Row(2, [None, None], "cell_count"),
        Row(3, ["4", None], None),
        Row(4, ["5", "6"], None),
        # Rows without a value are not rows, but the numbers stay as in the file.
        Row(7, ["7", "8"], None),
    ]


def test_the_same_header_two_times_keeps_both_columns(tmp_path: Path) -> None:
    table = one(tmp_path, "a.csv", b"Email,Name,Email\n1,2,3\n")
    assert table.headers == ["Email", "Name", "Email"]
    assert values(table) == [["1", "2", "3"]]


def test_headers_are_clean(tmp_path: Path) -> None:
    table = one(tmp_path, "a.csv", 'A\u200b ,"B\nC",\n1,2,3\n'.encode())
    assert table.headers == ["A", "B C", ""]


@pytest.mark.parametrize("size", [33_000, 200_000])
def test_a_long_cell_stops_only_its_row(tmp_path: Path, size: int) -> None:
    data = b"A,B\n1," + b"x" * size + b"\n3,4\n"
    assert list(one(tmp_path, "a.csv", data).rows()) == [
        Row(2, [None, None], "cell_too_long"),
        Row(3, ["3", "4"], None),
    ]


def test_a_long_line_stops_only_its_row(tmp_path: Path) -> None:
    data = b"A,B\n" + b"x," * 5_000_000 + b"\n3,4\n"
    assert [row.error for row in one(tmp_path, "a.csv", data).rows()] == ["row_too_long", None]


def test_a_record_that_never_ends_is_stopped(tmp_path: Path) -> None:
    data = b"A,B\n" + b'"\n",' * 1_100_000
    assert "row_too_long" in [row.error for row in one(tmp_path, "a.csv", data).rows()]


def test_an_open_quote_does_not_hide_the_last_rows(tmp_path: Path) -> None:
    rows = list(one(tmp_path, "a.csv", b'A,B\n1,2\n"3,4\n5,6\n7,8\n').rows())
    assert [row.error for row in rows] == [None, "open_quote"]


def test_the_rows_can_be_read_again(tmp_path: Path) -> None:
    table = one(tmp_path, "a.csv", b"A\n1\n2\n")
    first = table.rows()
    assert next(first).values == ["1"]
    assert values(table) == [["1"], ["2"]]
    assert next(first).values == ["2"]


# Workbooks and Parquet


def test_each_sheet_is_a_table(tmp_path: Path) -> None:
    people = (
        '<row r="2"><c r="B2" t="s"><v>0</v></c><c r="C2" t="s"><v>1</v></c>'
        '<c r="D2" t="s"><v>2</v></c><c r="E2" t="s"><v>3</v></c></row>'
        '<row r="4"><c r="B4"><v>9876543210.0</v></c><c r="C4" s="1"><v>46380</v></c>'
        '<c r="D4" t="b"><v>1</v></c><c r="E4"><v>10.50</v></c></row>'
        '<row r="5"><c r="E5" t="inlineStr"><is><t>x</t></is></c></row>'
    )
    shared = "".join(f"<si><t>{name}</t></si>" for name in ("Phone", "Date", "Active", "Size"))
    sheets = {
        "People": people,
        "Nothing": "",
        "Companies": f"<row>{text_cell('Company')}</row><row>{text_cell('Acme')}</row>",
    }
    first, second = read(
        tmp_path, "book.xlsx", book(sheets, shared, {"xl/media/image1.png": b"\x89PNG"})
    )
    assert (first.name, first.headers) == ("People", ["Phone", "Date", "Active", "Size"])
    assert list(first.rows()) == [
        Row(4, ["9876543210", "2026-12-24", "true", "10.5"], None),
        Row(5, [None, None, None, "x"], None),
    ]
    assert (second.name, second.headers, values(second)) == ("Companies", ["Company"], [["Acme"]])


def test_the_copy_of_a_workbook_goes_away(tmp_path: Path) -> None:
    tables = read(tmp_path, "a.xlsx", book({"S": f"<row>{text_cell('A')}</row>"}))
    assert len(list(tmp_path.iterdir())) == 2
    del tables
    assert [path.name for path in tmp_path.iterdir()] == ["upload"]


@pytest.mark.parametrize(
    ("sheet", "code"),
    [
        # Two cells, but the table between them has 17 thousand million cells.
        (
            '<row r="1"><c r="A1"><v>1</v></c></row>'
            '<row r="1048576"><c r="XFD1048576"><v>1</v></c></row>',
            "too_large",
        ),
        # One long shared text and many cells that use it.
        ("<row>" + '<c t="s"><v>0</v></c>' * 400 + "</row>" + "", "too_large"),
        ('<row><c r="A99999999"><v>1</v></c></row>', "unreadable"),
        ("<row>" * 200 + "</row>" * 200, "unreadable"),
        ("<row><c>", "unreadable"),
    ],
)
def test_a_hostile_sheet_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sheet: str, code: str
) -> None:
    monkeypatch.setattr(workbook, "MAX_TEXT", 1_000_000)
    shared = f"<si><t>{'x' * 30_000}</t></si>"
    assert_bad(code, tmp_path, "a.xlsx", book({"S": sheet}, shared))


def test_a_workbook_with_an_xml_entity_is_refused(tmp_path: Path) -> None:
    extra = {"xl/theme.xml": b'<!DOCTYPE a [<!ENTITY b "cc">]><a>&b;</a>'}
    data = book({"S": f"<row>{text_cell('A')}</row>"}, extra=extra)
    assert_bad("unsafe_archive", tmp_path, "a.xlsx", data)


def test_a_workbook_with_a_very_long_xml_token_is_refused(tmp_path: Path) -> None:
    extra = {"xl/theme.xml": b'<a b="' + b"x" * 6_000_000 + b'"/>'}
    data = book({"S": f"<row>{text_cell('A')}</row>"}, extra=extra)
    assert_bad("unreadable", tmp_path, "a.xlsx", data)


def test_a_workbook_has_a_size_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(workbook, "MAX_XML", 5000)
    data = book({"S": f"<row>{text_cell('A' * 5000)}</row>"})
    assert_bad("too_large", tmp_path, "a.xlsx", data)


def parquet(frame: pl.DataFrame) -> bytes:
    buffer = io.BytesIO()
    frame.write_parquet(buffer)
    return buffer.getvalue()


def test_parquet_gives_the_same_text(tmp_path: Path) -> None:
    frame = pl.DataFrame(
        {
            "phone": [9876543210.0, None],
            "size": [Decimal("10.50"), Decimal("100.00")],
            "on": [datetime.date(2026, 12, 24), None],
            "at": [datetime.datetime(2026, 12, 24), datetime.datetime(2026, 12, 24, 9, 30)],
            "active": [True, False],
            "tags": [["a", "b"], []],
            "raw": [b"abc", b"d"],
            "name": ["Asha", ""],
        }
    )
    table = one(tmp_path, "a.parquet", parquet(frame))
    assert (table.name, table.headers) == ("a.parquet", frame.columns)
    assert list(table.rows()) == [
        Row(2, ["9876543210", "10.5", "2026-12-24", "2026-12-24", "true", "a;b", "abc", "Asha"]),
        Row(3, [None, "100", None, "2026-12-24 09:30:00", "false", None, "d", None]),
    ]


def test_parquet_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = parquet(pl.DataFrame({"a": ["x" * 33_000, "y"]}))
    assert [row.error for row in one(tmp_path, "a.parquet", data).rows()] == ["cell_too_long", None]
    # A small file with very many equal values.
    data = parquet(pl.DataFrame({"a": ["x" * 1000] * 5000}))
    assert len(data) < 100_000
    assert_bad("too_large", tmp_path, "a.parquet", data, Limits(total_bytes=1_000_000))
    monkeypatch.setattr("prooflead.imports.readers.MAX_PARQUET", 100)
    assert_bad("too_large", tmp_path, "a.parquet", data)


# Archives


def test_a_gz_file(tmp_path: Path) -> None:
    table = one(tmp_path, "a.csv.gz", gzip.compress(b"A,B\n1,2\n"))
    assert (table.name, values(table)) == ("a.csv", [["1", "2"]])


def test_a_zip_file_with_each_format(tmp_path: Path) -> None:
    data = zipped(
        {
            "in/": b"",
            "in/a.csv": b"A\n1\n",
            "b.tsv.gz": gzip.compress(b"A\tB\n1\t2\n"),
            "c.xlsx": book({"S": f"<row>{text_cell('A')}</row><row>{text_cell('1')}</row>"}),
            "d.parquet": parquet(pl.DataFrame({"A": [1]})),
            "__MACOSX/in/._a.csv": b"\x00\x01",
            ".DS_Store": b"\x00",
        }
    )
    tables = read(tmp_path, "a.zip", data)
    assert [table.name for table in tables] == ["in/a.csv", "b.tsv", "c.xlsx/S", "d.parquet"]
    assert [values(table) for table in tables] == [[["1"]], [["1", "2"]], [["1"]], [["1"]]]


@pytest.mark.parametrize(
    "name", ["../../x.csv", "a/../../x.csv", "/etc/x.csv", "..\\x.csv", "C:\\x.csv", "\\\\h\\x.csv"]
)
def test_an_unsafe_path_is_refused(tmp_path: Path, name: str) -> None:
    assert_bad("unsafe_archive", tmp_path, "a.zip", zipped({"a.csv": b"A\n1\n", name: b"A\n1\n"}))


@pytest.mark.parametrize("name", ["b.zip", "b.zip.gz", "b.csv.gz.gz"])
def test_an_archive_in_an_archive_is_refused(tmp_path: Path, name: str) -> None:
    data = zipped({"a.csv": b"A\n1\n"})
    if name.endswith(".gz"):
        data = gzip.compress(data)
    assert_bad("unsafe_archive", tmp_path, "a.zip", zipped({name: data}))


def test_an_encrypted_entry_is_refused(tmp_path: Path) -> None:
    data = bytearray(zipped({"a.csv": b"A\n1\n"}))
    data[data.index(b"PK\x01\x02") + 8] |= 1
    assert_bad("unsafe_archive", tmp_path, "a.zip", bytes(data))


def test_a_link_and_a_repeated_name_are_refused(tmp_path: Path) -> None:
    link = zipfile.ZipInfo("a.csv")
    link.external_attr = 0o120777 << 16
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(link, "/etc/passwd")
    assert_bad("unsafe_archive", tmp_path, "a.zip", buffer.getvalue())
    data = zipped({"a.csv": b"A\n1\n", "b.csv": b"A\n2\n"}).replace(b"b.csv", b"a.csv")
    assert_bad("unsafe_archive", tmp_path, "a.zip", data)


def test_decompression_has_a_limit(tmp_path: Path) -> None:
    small = Limits(total_bytes=1_000_000)
    bomb = b"A\n" + b"1\n" * 1_000_000
    assert_bad("too_large", tmp_path, "a.zip", zipped({"a.csv": bomb}), small)
    assert_bad("too_large", tmp_path, "a.csv.gz", gzip.compress(bomb), small)
    assert_bad("too_large", tmp_path, "a.zip", zipped({"a.csv.gz": gzip.compress(bomb)}), small)
    # Each file is below the limit, but all files together are not.
    half = gzip.compress(bomb[:700_000])
    assert_bad("too_large", tmp_path, "a.zip", zipped({"a.csv.gz": half, "b.csv.gz": half}), small)
    data = zipped({"a.parquet": b"PAR1" + b"\0" * 2_000_000})
    assert_bad("too_large", tmp_path, "a.zip", data, small)
    assert_bad("too_large", tmp_path, "a.parquet.gz", gzip.compress(b"\0" * 2_000_000), small)


def test_a_false_size_in_a_zip_does_not_pass_the_limit(tmp_path: Path) -> None:
    data = bytearray(zipped({"a.csv": b"A\n" + b"1\n" * 1_000_000}))
    at = data.index(b"PK\x01\x02") + 24
    data[at : at + 4] = struct.pack("<I", 100)
    assert_bad("unreadable", tmp_path, "a.zip", bytes(data), Limits(total_bytes=1000))


def test_a_zip_with_a_place_before_its_start_is_unreadable(tmp_path: Path) -> None:
    data = bytearray(zipped({"a.csv": b"A\n1\n"}))
    end = data.index(b"PK\x05\x06") + 16
    data[end : end + 4] = struct.pack("<I", struct.unpack("<I", data[end : end + 4])[0] + 5)
    assert_bad("unreadable", tmp_path, "a.zip", bytes(data))


def test_a_damaged_parquet_file_is_unreadable(tmp_path: Path) -> None:
    data = parquet(pl.DataFrame({"A": ["SECRET", "x"] * 50}))
    for cut in range(8, len(data) - 8, 40):
        changed = data[:cut] + bytes(8) + data[cut + 8 :]
        try:
            rows = [list(table.rows()) for table in read(tmp_path, "a.parquet", changed)]
        except BadFile as error:
            assert str(error) == "unreadable"
        else:
            assert rows


def test_a_copy_stops_before_the_disk_is_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(archives, "MIN_FREE", 2**62)
    data = gzip.compress(parquet(pl.DataFrame({"A": [1]})))
    assert_bad("no_space", tmp_path, "a.parquet.gz", data)


def test_a_zip_with_too_many_entries_is_refused(tmp_path: Path) -> None:
    data = zipped({f"{n}.csv": b"A\n1\n" for n in range(11)})
    assert_bad("too_large", tmp_path, "a.zip", data, Limits(entries=10))
    data = zipped({f"{n}{'x' * 200}.csv": b"" for n in range(10_000)}, zipfile.ZIP_STORED)
    assert_bad("too_large", tmp_path, "a.zip", data)


# Files from the connector


def connector(tables: object, files: dict[str, bytes]) -> bytes:
    manifest = json.dumps({"format": 1, "tables": tables}).encode()
    return zipped({"manifest.json": manifest} | files)


def part(text: str) -> bytes:
    return gzip.compress(text.encode())


COLUMNS = [{"name": "ID", "type": "int"}, {"name": "Name", "type": "text"}]


def test_a_connector_file_gives_the_tables_of_its_manifest(tmp_path: Path) -> None:
    contacts = {
        "name": "Contacts",
        "parts": ["Contacts/00001.csv.gz", "Contacts/00002.csv.gz"],
        "rows": 3,
        "columns": COLUMNS,
    }
    nothing = {"name": "dbo.Empty", "parts": [], "rows": 0, "columns": COLUMNS}
    files = {
        "Contacts/00001.csv.gz": part('ID,Name\n1,"José\nX"\n2,b;c\n'),
        "Contacts/00002.csv.gz": part("ID,Name\n3,\n"),
    }
    first, second = read(tmp_path, "out.zip", connector([contacts, nothing], files))
    assert (first.name, first.headers) == ("Contacts", ["ID", "Name"])
    # The numbers continue in the next part.
    assert list(first.rows()) == [
        Row(2, ["1", "José\nX"]),
        Row(3, ["2", "b;c"]),
        Row(4, ["3", None]),
    ]
    assert (second.name, second.headers, values(second)) == ("dbo.Empty", ["ID", "Name"], [])


@pytest.mark.parametrize(
    ("parts", "text"),
    [
        (["T/00002.csv.gz"], "ID,Name\n1,a\n"),
        (["T/00001.csv.gz", "T/00001.csv.gz"], "ID,Name\n1,a\n"),
        (["T/00001.csv.gz"], "Name,ID\n1,a\n"),
        (["T/00001.csv.gz"], ""),
        ("T/00001.csv.gz", "ID,Name\n1,a\n"),
    ],
)
def test_an_incorrect_manifest_is_refused(tmp_path: Path, parts: object, text: str) -> None:
    table = {"name": "T", "parts": parts, "rows": 1, "columns": COLUMNS}
    assert_bad("unreadable", tmp_path, "a.zip", connector([table], {"T/00001.csv.gz": part(text)}))


# Files that are not usable


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("a.xlsx", b"A,B\n1,2\n"),
        ("a.parquet", b"A,B\n1,2\n"),
        ("a.zip", b"A,B\n1,2\n"),
        ("a.csv.gz", b"A,B\n1,2\n"),
        ("a.csv", book({"S": f"<row>{text_cell('A')}</row>"})),
        ("a.csv", gzip.compress(b"A,B\n1,2\n")),
        ("a.csv", b"%PDF-1.7\n1,2\n"),
        ("a.csv", bytes(range(256)) * 10),
        ("a.xlsx", zipped({"a.csv": b"A\n1\n"})),
        ("a.csv.gz", gzip.compress(b"A,B\n1,2\n")[:-9]),
        ("a.zip", zipped({"a.csv": b"A\n1\n"})[:-30]),
        ("a.zip", zipped({"a.pdf": b"A\n1\n"})),
        ("a.exe", b"A,B\n1,2\n"),
        ("a", b"A,B\n1,2\n"),
    ],
)
def test_an_incorrect_file_is_unreadable(tmp_path: Path, name: str, data: bytes) -> None:
    assert_bad("unreadable", tmp_path, name, data)


@pytest.mark.parametrize("name", ["a.mdb", "A.ACCDB"])
def test_an_access_file_needs_the_connector(tmp_path: Path, name: str) -> None:
    assert_bad("access_file", tmp_path, name, b"\x00\x01\x00\x00Standard ACE DB")


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("a.csv", b""),
        ("a.xlsx", b""),
        ("a.csv", b"\xef\xbb\xbf\r\n \n,,\n"),
        ("a.csv.gz", gzip.compress(b"")),
        ("a.xlsx", book({"S": ""})),
        ("a.zip", zipped({})),
    ],
)
def test_an_empty_file(tmp_path: Path, name: str, data: bytes) -> None:
    assert_bad("empty", tmp_path, name, data)


def test_a_file_has_at_most_500_columns(tmp_path: Path) -> None:
    header = [f"c{n}" for n in range(501)]
    assert len(one(tmp_path, "a.csv", ",".join(header[:500]).encode()).headers) == 500
    files = {
        "a.csv": ",".join(header).encode(),
        "a.xlsx": book({"S": f"<row>{''.join(map(text_cell, header))}</row>"}),
        "a.parquet": parquet(pl.DataFrame({name: [1] for name in header})),
    }
    for name, data in files.items():
        assert_bad("too_many_columns", tmp_path, name, data)


def test_a_large_file_streams(tmp_path: Path) -> None:
    path = tmp_path / "large.csv"
    with path.open("w") as file:
        file.write("Name,Email,Company,Title,Note\n")
        for n in range(200_000):
            file.write(f"Person {n},p{n}@acme.example,Acme {n},Head of Sales,{'x' * 600}\n")
    assert path.stat().st_size > 120 * 2**20
    code = """
import resource, sys
from pathlib import Path
from prooflead.imports.readers import open_tables
peak = lambda: resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
before = peak()
(table,) = open_tables(Path(sys.argv[1]), "large.csv")
print(sum(1 for _ in table.rows()), peak() - before)
"""
    result = subprocess.run(  # noqa: S603 - the command is fixed
        [sys.executable, "-c", code, str(path)], capture_output=True, text=True, check=True
    )
    rows, memory = map(int, result.stdout.split())
    assert rows == 200_000
    assert memory < 100
