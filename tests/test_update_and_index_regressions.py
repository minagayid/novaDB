"""Regressions found while wiring a Node client to the HTTP service.

All three were silent: two lost or corrupted data without raising, and the third
returned an empty result that reads as "no such row".

1. UPDATE dropped any quoted value containing - + * or / (every ISO timestamp),
   because the expression compiler read it as arithmetic.
2. UPDATE ... SET col = NULL wrote an internal sentinel instead of NULL: silent in
   memory, a WAL serialisation crash on disk.
3. A lookup on an indexed column with a compound predicate returned no rows.
"""
from __future__ import annotations

import tempfile

from novadb.engine import Engine


def _engine() -> Engine:
    return Engine(tempfile.mkdtemp())


def test_update_keeps_a_quoted_timestamp():
    engine = _engine()
    engine.execute("CREATE TABLE users (id TEXT PRIMARY KEY, last_seen_at TEXT)")
    engine.execute("INSERT INTO users VALUES ('u1', NULL)")
    engine.execute("UPDATE users SET last_seen_at = '2026-12-16T12:00:00.000Z' WHERE id = 'u1'")
    rows = engine.execute("SELECT last_seen_at FROM users WHERE id = 'u1'")
    assert rows == [{"last_seen_at": "2026-12-16T12:00:00.000Z"}], rows


def test_update_keeps_a_quoted_string_with_a_dash():
    engine = _engine()
    engine.execute("CREATE TABLE notes (id TEXT PRIMARY KEY, title TEXT)")
    engine.execute("INSERT INTO notes VALUES ('n1', 'draft')")
    engine.execute("UPDATE notes SET title = 'Cooling v2 - draft' WHERE id = 'n1'")
    rows = engine.execute("SELECT title FROM notes WHERE id = 'n1'")
    assert rows == [{"title": "Cooling v2 - draft"}], rows


def test_update_can_clear_a_column_to_null():
    engine = _engine()
    engine.execute("CREATE TABLE notes (id TEXT PRIMARY KEY, note TEXT)")
    engine.execute("INSERT INTO notes VALUES ('n1', 'something')")
    engine.execute("UPDATE notes SET note = NULL WHERE id = 'n1'")
    rows = engine.execute("SELECT note FROM notes WHERE id = 'n1'")
    assert rows == [{"note": None}], rows


def test_update_to_null_survives_a_durable_reopen():
    """The sentinel only crashed once the WAL was written, so test on disk."""
    path = tempfile.mkdtemp()
    engine = Engine(path)
    engine.execute("CREATE TABLE notes (id TEXT PRIMARY KEY, note TEXT)")
    engine.execute("INSERT INTO notes VALUES ('n1', 'something')")
    engine.execute("UPDATE notes SET note = NULL WHERE id = 'n1'")
    rows = Engine(path).execute("SELECT note FROM notes WHERE id = 'n1'")
    assert rows == [{"note": None}], rows


def test_indexed_lookup_with_a_compound_predicate():
    engine = _engine()
    engine.execute("CREATE TABLE identities (id TEXT PRIMARY KEY, provider TEXT, subject TEXT)")
    engine.execute("CREATE INDEX identities_provider ON identities (provider)")
    engine.execute("INSERT INTO identities VALUES ('i1', 'google', 'sub-abc')")
    engine.execute("INSERT INTO identities VALUES ('i2', 'google', 'sub-other')")
    rows = engine.execute("SELECT id FROM identities WHERE provider = 'google' AND subject = 'sub-abc'")
    assert rows == [{"id": "i1"}], rows
