"""A batch larger than one storage page must not fail.

`executemany` used to put every row in a single page record, so on a durable
database a batch of about 300 rows raised `record exceeds page capacity`. The
limit was invisible in memory, which is why the benchmark numbers never showed
it.
"""
from __future__ import annotations

import tempfile

from novadb.engine import Engine


def _durable() -> tuple[Engine, str]:
    path = tempfile.mkdtemp()
    return Engine(path), path


def test_batch_of_one_thousand_rows_lands_on_disk():
    engine, _ = _durable()
    engine.execute("CREATE TABLE events (id INT PRIMARY KEY, kind TEXT, note TEXT)")
    statement = engine.prepare("INSERT INTO events VALUES (?, ?, ?)")
    rows = [(i, "signup" if i % 2 else "login", f"note-{i}") for i in range(1000)]
    statement.executemany(rows)
    assert engine.execute("SELECT count(*) AS n FROM events") == [{"n": 1000}]


def test_large_batch_survives_a_reopen():
    engine, path = _durable()
    engine.execute("CREATE TABLE events (id INT PRIMARY KEY, kind TEXT, note TEXT)")
    engine.prepare("INSERT INTO events VALUES (?, ?, ?)").executemany(
        [(i, "signup", f"note-{i}") for i in range(1000)]
    )
    reopened = Engine(path)
    assert reopened.execute("SELECT count(*) AS n FROM events") == [{"n": 1000}]
    assert reopened.execute("SELECT note FROM events WHERE id = 777") == [{"note": "note-777"}]


def test_many_small_batches_accumulate_correctly():
    engine, path = _durable()
    engine.execute("CREATE TABLE events (id INT PRIMARY KEY, kind TEXT, note TEXT)")
    statement = engine.prepare("INSERT INTO events VALUES (?, ?, ?)")
    for batch in range(10):
        statement.executemany([(batch * 100 + i, "signup", f"n{batch}-{i}") for i in range(100)])
    assert engine.execute("SELECT count(*) AS n FROM events") == [{"n": 1000}]
    assert Engine(path).execute("SELECT count(*) AS n FROM events") == [{"n": 1000}]
