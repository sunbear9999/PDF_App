"""The project sqlite3 connection is shared by the GUI thread and every
background worker. Python's sqlite3 does not serialize concurrent use of one
connection, so a worker mid-query while another thread closed it segfaulted the
whole app — reproducibly, on project load with the notes dock open.
"""
import sqlite3
import threading

from core.db.threadsafe_connection import ThreadSafeConnection


def _connection(tmp_path, rows=400):
    raw = sqlite3.connect(
        tmp_path / "p.db", check_same_thread=False, isolation_level=None
    )
    raw.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    raw.executemany(
        "INSERT INTO t (v) VALUES (?)", [(f"row-{i}",) for i in range(rows)]
    )
    return ThreadSafeConnection(raw, threading.RLock())


def test_proxy_behaves_like_a_connection(tmp_path):
    conn = _connection(tmp_path, rows=3)
    cursor = conn.cursor()
    cursor.execute("SELECT v FROM t ORDER BY id")
    assert cursor.fetchall() == [("row-0",), ("row-1",), ("row-2",)]
    assert conn.execute("SELECT COUNT(*) FROM t").fetchone() == (3,)
    assert [row[0] for row in conn.execute("SELECT v FROM t ORDER BY id")] == [
        "row-0", "row-1", "row-2",
    ]
    conn.close()


def test_concurrent_readers_and_writers_do_not_corrupt_the_connection(tmp_path):
    conn = _connection(tmp_path)
    errors = []

    def read():
        try:
            for _ in range(60):
                conn.execute("SELECT v FROM t ORDER BY id").fetchall()
        except Exception as exc:                     # pragma: no cover
            errors.append(exc)

    def write():
        try:
            for i in range(60):
                conn.execute("INSERT INTO t (v) VALUES (?)", (f"w-{i}",))
        except Exception as exc:                     # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=read) for _ in range(4)]
    threads += [threading.Thread(target=write) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    conn.close()


def test_close_waits_for_an_in_flight_statement(tmp_path):
    """close() must not run while another thread is stepping a statement.

    The lock is what turns the old use-after-free into, at worst, a clean
    ProgrammingError on a cursor held across the close.
    """
    conn = _connection(tmp_path, rows=3000)
    failures = []
    started = threading.Event()

    def read():
        try:
            for _ in range(40):
                started.set()
                conn.execute("SELECT v FROM t ORDER BY v").fetchall()
        except sqlite3.ProgrammingError:
            pass                                     # connection closed: expected
        except Exception as exc:                     # pragma: no cover
            failures.append(exc)

    reader = threading.Thread(target=read)
    reader.start()
    started.wait(2)
    conn.close()
    reader.join(10)
    assert not reader.is_alive()
    assert failures == []
