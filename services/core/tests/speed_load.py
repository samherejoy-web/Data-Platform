"""Measures the load of a file with synthetic people. pytest does not collect it by default.

Run it when the computer has no other work:
LOAD_ROWS=200000 pytest tests/speed_load.py -s
"""

import os
import time
from collections import Counter
from typing import Any

import test_load
from sqlalchemy import event
from sqlalchemy.engine import Engine
from test_load import Kit

kit = test_load.kit
ROWS = int(os.environ.get("LOAD_ROWS", "20000"))
CITIES = ["Pune", "Mumbai", "Chennai", "Kochi", "Delhi"]
TITLES = ["CTO", "CEO", "Director of Sales", "Data Engineer", "HR Manager"]


def _row(n: int) -> dict[str, str]:
    company = n % max(ROWS // 10, 1)
    return {
        "full_name": f"First{n % 5000} Last{n}",
        "title": TITLES[n % 5],
        "city": CITIES[n % 5],
        "country": "India",
        "primary_email": f"p{n}@company{company}.example",
        "mobile_phone": f"+9198{n:08d}",
        "company_name": f"Company {company}",
        "domain": f"company{company}.example",
        "company_country": "India",
    }


async def test_the_speed_of_a_load(kit: Kit) -> None:
    batch = await kit.add(*(_row(n) for n in range(ROWS)))
    spent: Counter[str] = Counter()
    calls: Counter[str] = Counter()

    def before(connection: Any, cursor: Any, statement: str, *rest: Any) -> None:
        connection.info["start"] = time.monotonic()

    def after(connection: Any, cursor: Any, statement: str, *rest: Any) -> None:
        name = " ".join(statement.split())[:110]
        spent[name] += time.monotonic() - connection.info["start"]
        calls[name] += 1

    event.listen(Engine, "before_cursor_execute", before)
    event.listen(Engine, "after_cursor_execute", after)
    start = time.monotonic()
    counts = await kit.run(batch, chunk=int(os.environ.get("LOAD_CHUNK", "1000")))
    seconds = time.monotonic() - start
    event.remove(Engine, "before_cursor_execute", before)
    event.remove(Engine, "after_cursor_execute", after)
    print(f"\nSQL: {sum(spent.values()):.1f} s")
    for name, value in spent.most_common(16):
        print(f"{value:7.1f} s {calls[name]:6} {name}")
    assert counts.created == ROWS
    [size] = await kit.all(
        "SELECT sum(pg_total_relation_size(c.oid))::bigint AS bytes FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'core' AND c.relkind = 'r'"
    )
    print(f"\n{ROWS} rows, {seconds:.1f} s, {ROWS / seconds:.0f} rows/s, {size['bytes']} bytes")
