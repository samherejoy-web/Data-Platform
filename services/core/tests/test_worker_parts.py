"""The groups of the workers. In the cloud, the group `files` has no way to the internet."""

from typing import Any, cast

import pytest

from prooflead.bounces import service as bounces
from prooflead.checks.email import NoEmailCheck
from prooflead.exports.service import RUN as EXPORT
from prooflead.listaudit import service as list_audits
from prooflead.reseal import RESEAL
from prooflead.search.compare import CHECK
from prooflead.search.copy import REBUILD
from prooflead.worker import STEPS, make_queues, part_of

FILES = {*STEPS, bounces.PROCESS, list_audits.READ}
REST = {EXPORT, RESEAL, REBUILD, CHECK, list_audits.RUN}
# The queues only keep these objects here.
NOTHING = cast(Any, object())


def kinds(part: str) -> list[str]:
    queues = make_queues(
        part, NOTHING, NOTHING, NOTHING, NOTHING, NOTHING, NoEmailCheck(), list_audits.NoListCheck()
    )
    return sorted(kind for queue in queues for kind in queue.kinds)


def test_each_job_has_one_group_and_only_one_group_reads_files() -> None:
    assert kinds("files") == sorted(FILES)
    assert kinds("rest") == sorted(REST)


def test_one_server_does_all_work_in_one_process() -> None:
    assert kinds("all") == sorted(FILES | REST)


def test_the_command_names_the_group() -> None:
    assert part_of([]) == "all"
    assert part_of(["files"]) == "files"
    with pytest.raises(SystemExit, match="files, rest"):
        part_of(["other"])
