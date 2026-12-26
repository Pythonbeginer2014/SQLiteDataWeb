import os
import threading
from contextlib import contextmanager
from typing import Any, Generator
import duckdb
import pandas as pd

class SmartSyncReadOnlyDB:
    """
    Remembers the first db_path passed in and keeps its read-only DuckDB connection open.
    - Passing the same db_path (or None) reuses the active connection with zero overhead.
    - Passing a different db_path automatically closes the old one and opens the new one.
    """

    def __init__(
        self,
        memory_limit: str = "16GB",
        threads: int = 8,
        temp_directory: str = r"D:/data/duckdb_temp",
    ):
        self.memory_limit = memory_limit
        self.threads = threads
        self.temp_directory = temp_directory
        self._current_path: str | None = None
        self._conn: duckdb.DuckDBPyConnection | None = None
        self._lock = threading.Lock()

    def _normalize_path(self, db_path: str) -> str:
        clean = db_path.replace("file:", "").split("?")[0]
        return os.path.abspath(clean).replace("\\", "/")

    def _is_sqlite_file(self, clean_path: str) -> bool:
        return clean_path.lower().endswith((".sqlite", ".sqlite3", ".db"))

    def _open_new_connection(self, clean_path: str) -> duckdb.DuckDBPyConnection:
        os.makedirs(self.temp_directory, exist_ok=True)
        config = {
            "memory_limit": self.memory_limit,
            "threads": self.threads,
            "temp_directory": self.temp_directory,
        }

        if self._is_sqlite_file(clean_path):
            conn = duckdb.connect(":memory:", config=config)
            conn.execute("INSTALL sqlite; LOAD sqlite;")
            conn.execute(f"ATTACH '{clean_path}' AS sqlite_db (TYPE sqlite, READ_ONLY);")
            conn.execute("USE sqlite_db;")
        else:
            conn = duckdb.connect(clean_path, read_only=True, config=config)

        return conn

    @contextmanager
    def session(self, db_path: str | None = None) -> Generator[duckdb.DuckDBPyConnection, None, None]:
        """
        Yields a thread-safe cursor on the active database.
        - If db_path is passed and differs from the active DB, switches to the new DB.
        - If db_path is the same (or None), keeps using the currently active DB.
        """
        with self._lock:
            if db_path is not None:
                target_path = self._normalize_path(db_path)
                if self._conn is None or self._current_path != target_path:
                    if self._conn is not None:
                        self._conn.close()
                        self._conn = None
                    self._conn = self._open_new_connection(target_path)
                    self._current_path = target_path
            elif self._conn is None:
                raise ValueError("No active database yet. You must pass 'db_path' on the first call.")

            cursor = self._conn.cursor()

        try:
            yield cursor
        finally:
            cursor.close()

    def read_df(
        self,
        query: str,
        db_path: str | None = None,
        params: list[Any] | tuple[Any, ...] | None = None,
    ) -> pd.DataFrame:
        """
        Executes a SQL query and returns a Pandas DataFrame.
        Pass 'db_path' on the first call; subsequent calls keep using it until a new 'db_path' is passed.
        """
        with self.session(db_path) as cur:
            return cur.execute(query, list(params) if params else []).df()

    def close(self) -> None:
        """Call once at shutdown to release the active file handle and memory."""
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
                self._current_path = None

# Initialize cleanly with no default path
duckdb_manager = SmartSyncReadOnlyDB(memory_limit="16GB", threads=8)


from duckdb_pandas_db import duckdb_manager

try:
    # 1. First call: passes db_path -> opens db1 and remembers it
    df1 = duckdb_manager.read_df(
        "SELECT id, title FROM books WHERE category = ?",
        db_path=r"D:/data/db1.sqlite",
        params=["science"],
    )

    # 2. Next call (passing same path OR omitting db_path): keeps using db1!
    df2 = duckdb_manager.read_df(
        "SELECT count(*) AS total FROM books",
        db_path=r"D:/data/db1.sqlite",
    )
    df3 = duckdb_manager.read_df("SELECT * FROM books LIMIT 10")

    # 3. Pass a new db_path -> automatically closes db1 and switches to db2!
    df4 = duckdb_manager.read_df(
        "SELECT * FROM events WHERE year = ?",
        db_path=r"D:/data/db2.sqlite",
        params=[2026],
    )

    # 4. Subsequent calls without db_path keep using db2!
    df5 = duckdb_manager.read_df("SELECT count(*) FROM events")

finally:
    duckdb_manager.close()





