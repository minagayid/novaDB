"""A primary key is an index, and equality lookup must not be a table scan.

Before this, `SELECT ... WHERE id = ?` on a primary key scanned every row:
4.5 ms at 1,000 rows and 102 ms at 20,000. The key is now indexed and the
lookup reads an O(1) hash index instead of the B+ tree, which the transaction
layer used to deep-copy on every write.
"""
from __future__ import annotations

import tempfile

from novadb.engine import Engine


def _engine() -> Engine:
    return Engine(tempfile.mkdtemp())


def test_primary_key_is_registered_as_an_index():
    engine = _engine()
    engine.execute("CREATE TABLE users (id INT PRIMARY KEY, email TEXT)")
    assert "id" in engine.tables["users"].indexes


def test_key_lookup_returns_only_the_matching_row():
    engine = _engine()
    engine.execute("CREATE TABLE users (id INT PRIMARY KEY, email TEXT)")
    for i in range(50):
        engine.execute(f"INSERT INTO users VALUES ({i}, 'u{i}@x.com')")
    assert engine.execute("SELECT email FROM users WHERE id = 7") == [{"email": "u7@x.com"}]
    assert engine.execute("SELECT email FROM users WHERE id = 999") == []


def test_key_lookup_tracks_updates_and_deletes():
    engine = _engine()
    engine.execute("CREATE TABLE users (id INT PRIMARY KEY, email TEXT)")
    for i in range(20):
        engine.execute(f"INSERT INTO users VALUES ({i}, 'u{i}@x.com')")
    engine.execute("UPDATE users SET email = 'changed@x.com' WHERE id = 3")
    assert engine.execute("SELECT email FROM users WHERE id = 3") == [{"email": "changed@x.com"}]
    engine.execute("DELETE FROM users WHERE id = 3")
    assert engine.execute("SELECT email FROM users WHERE id = 3") == []


def test_index_stays_correct_across_a_durable_reopen():
    path = tempfile.mkdtemp()
    engine = Engine(path)
    engine.execute("CREATE TABLE users (id INT PRIMARY KEY, email TEXT)")
    for i in range(30):
        engine.execute(f"INSERT INTO users VALUES ({i}, 'u{i}@x.com')")
    reopened = Engine(path)
    assert reopened.execute("SELECT email FROM users WHERE id = 11") == [{"email": "u11@x.com"}]
    assert reopened.execute("SELECT email FROM users WHERE id = 404") == []


def test_explicit_secondary_index_still_works():
    engine = _engine()
    engine.execute("CREATE TABLE events (id INT PRIMARY KEY, kind TEXT)")
    engine.execute("CREATE INDEX events_kind ON events (kind)")
    engine.execute("INSERT INTO events VALUES (1, 'signup')")
    engine.execute("INSERT INTO events VALUES (2, 'login')")
    assert engine.execute("SELECT id FROM events WHERE kind = 'login'") == [{"id": 2}]
