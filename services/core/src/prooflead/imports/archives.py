"""Limits and checks for uploaded files. Each file here is hostile input."""

import errno
import gzip
import shutil
import tempfile
import weakref
import zipfile
import zlib
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from io import FileIO
from pathlib import Path
from typing import IO, cast
from xml.parsers.expat import ExpatError

import polars as pl
from python_calamine import CalamineError

Opener = Callable[[], AbstractContextManager[IO[bytes]]]

CHUNK = 2**20
# A copy stops before the disk has less than this.
MIN_FREE = 256 * 2**20
# The list of entries of a zip file goes to memory. 1000 usual entries need less than 200 kB.
_MAX_ZIP_LIST = 2 * 2**20


class BadFile(Exception):
    """The import cannot use this file. The code is the only text, so it shows no content.

    Codes: empty, unreadable, unsafe_archive, too_large, too_many_columns, no_space, access_file,
    no_header, parts_missing.
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


_BROKEN = (
    CalamineError,
    EOFError,
    ExpatError,
    NotImplementedError,
    UnicodeError,
    gzip.BadGzipFile,
    pl.exceptions.PolarsError,
    zipfile.BadZipFile,
    zlib.error,
)


@contextmanager
def guard() -> Iterator[None]:
    """Hides the errors of the libraries, because their text can show content of the file.

    An error of the disk is not an error of the file, so it goes through.
    """
    try:
        yield
    except _BROKEN:
        raise BadFile("unreadable") from None
    except BaseException as error:
        # A panic of a Rust library is not an Exception. A zip file can give a place before its
        # start, and then the seek fails with EINVAL.
        if type(error).__name__ == "PanicException" or (
            isinstance(error, OSError) and error.errno == errno.EINVAL
        ):
            raise BadFile("unreadable") from None
        raise


class Budget:
    """The bytes that all parts of one upload can still use."""

    def __init__(self, total: int) -> None:
        self._left = total

    def take(self, size: int) -> None:
        self._left -= size
        if self._left < 0:
            raise BadFile("too_large")


class WorkFolder:
    """A folder next to the upload. It goes away with the last table that needs it."""

    def __init__(self, upload: Path) -> None:
        self._parent = upload.parent
        self._path: Path | None = None
        self._files = 0

    def file(self, suffix: str) -> Path:
        """A path for a new file."""
        if self._path is None:
            self._path = Path(tempfile.mkdtemp(prefix="import-", dir=self._parent))
            weakref.finalize(self, shutil.rmtree, self._path, ignore_errors=True)
        self._files += 1
        return self._path / f"{self._files}{suffix}"

    def remove(self) -> None:
        if self._path:
            shutil.rmtree(self._path, ignore_errors=True)


def copy(opener: Opener, target: Path, budget: Budget) -> None:
    with opener() as source, target.open("wb") as file:
        while chunk := source.read(CHUNK):
            budget.take(len(chunk))
            if shutil.disk_usage(target.parent).free < MIN_FREE:
                raise BadFile("no_space")
            file.write(chunk)


def gunzip(opener: Opener) -> Opener:
    @contextmanager
    def unpacked() -> Iterator[IO[bytes]]:
        with opener() as raw, gzip.GzipFile(fileobj=raw) as file:
            yield cast(IO[bytes], file)

    return unpacked


class _ShortReads(FileIO):
    """zipfile reads the list of entries in one step, with a size that the file gives."""

    def read(self, size: int | None = -1, /) -> bytes:
        if size is None or size < 0 or size > _MAX_ZIP_LIST:
            raise BadFile("too_large")
        return super().read(size) or b""


@contextmanager
def open_zip(path: Path) -> Iterator[zipfile.ZipFile]:
    with _ShortReads(path) as file, zipfile.ZipFile(file) as archive:
        yield archive


def zip_entries(path: Path, limit: int) -> list[zipfile.ZipInfo]:
    """The files in a zip file, after a check of all names. A folder is not a file."""
    with open_zip(path) as archive:
        entries = archive.infolist()
    if len(entries) > limit:
        raise BadFile("too_large")
    seen = set()
    for entry in entries:
        name = entry.orig_filename.replace("\\", "/")
        kind = entry.external_attr >> 16 & 0o170000
        if (
            name.startswith("/")
            or name[1:2] == ":"
            or ".." in name.split("/")
            or "\0" in name
            or name.casefold() in seen
            or entry.flag_bits & 0x41  # Encrypted.
            or kind not in (0, 0o100000, 0o040000)  # A link or a device.
        ):
            raise BadFile("unsafe_archive")
        if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise BadFile("unreadable")
        seen.add(name.casefold())
    return [entry for entry in entries if not entry.is_dir()]


def zip_member(path: Path, name: str) -> Opener:
    """zipfile never gives more bytes than the size in the list of entries."""

    @contextmanager
    def member() -> Iterator[IO[bytes]]:
        with open_zip(path) as archive, archive.open(name) as file:
            yield file

    return member
