import atexit
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator
from urllib.parse import unquote

import duckdb
import pandas as pd


# pip install duckdb duckdb-core-ext-sqlite

script_root = Path(__file__).resolve().parent

class SmartSyncReadOnlyDB:
    """
    Thread-safe, single-connection database manager.

    Features:
        1. Maintains only ONE active database connection.
        2. Supports DuckDB and SQLite databases.
        3. All database access is serialized across threads.
        4. Database switching automatically closes the old connection.
        5. Same database path reuses the existing connection.
        6. Passing None reuses the currently active database.
        7. Source databases are opened READ-ONLY.
        8. Automatically closes the connection at Python exit.

    Threading:
        Thread A -> acquires lock -> executes query -> releases lock
        Thread B -> waits for lock -> executes query -> releases lock

    Database switching:
        Thread A -> Database 1
        Thread B -> Database 2
        Thread C -> Database 2

    Only one connection exists at any given time.
    """

    def __init__(
            self,
            memory_limit: str = "16GB",
            threads: int = 8,
            temp_directory: str = f"{script_root}\\duckdb_temp",
    ):

        self.memory_limit = memory_limit
        self.threads = threads
        self.temp_directory = temp_directory

        # Active database
        self._current_path: str | None = None
        self._conn: duckdb.DuckDBPyConnection | None = None

        # One lock protects the entire database lifecycle,
        # including query execution and database switching.
        self._lock = threading.RLock()

        # SQLite extension installation status
        self._sqlite_installed = False

        # Lifecycle
        self._closed = False

        os.makedirs(self.temp_directory, exist_ok=True)

        # Automatic cleanup
        atexit.register(self.close)

    # --------------------------------------------------
    # Normalize database path
    # --------------------------------------------------

    @staticmethod
    def _normalize_path(db_path: str) -> str:

        clean = db_path.strip()

        if clean.lower().startswith("file:"):
            clean = clean[5:].split("?")[0]

            clean = unquote(clean)

        return str(
            Path(clean).expanduser().resolve()
        ).replace("\\", "/")

    # --------------------------------------------------
    # Detect SQLite database
    # --------------------------------------------------

    @staticmethod
    def _is_sqlite_file(clean_path: str) -> bool:

        return clean_path.lower().endswith(
            (".sqlite", ".sqlite3", ".db")
        )

    # --------------------------------------------------
    # DuckDB configuration
    # --------------------------------------------------

    def _get_config(self) -> dict:

        return {
            "memory_limit": self.memory_limit,
            "threads": self.threads,
            "temp_directory": self.temp_directory,
        }

    # --------------------------------------------------
    # Initialize SQLite extension
    # --------------------------------------------------

    def _ensure_sqlite_extension(self):

        if self._sqlite_installed:
            return

        # Called while holding the main lock.
        # Therefore, no additional SQLite lock is needed.

        try:

            self._conn.execute("LOAD sqlite;")

        except duckdb.Error:

            self._conn.execute("INSTALL sqlite;")
            self._conn.execute("LOAD sqlite;")

        self._sqlite_installed = True

    # --------------------------------------------------
    # Open new database connection
    # --------------------------------------------------

    def _open_new_connection(
            self,
            clean_path: str
    ) -> duckdb.DuckDBPyConnection:

        if not os.path.isfile(clean_path):
            raise FileNotFoundError(
                f"Database file not found: {clean_path}"
            )

        if self._is_sqlite_file(clean_path):

            # SQLite is accessed through DuckDB.
            conn = duckdb.connect(
                ":memory:",
                config=self._get_config()
            )

            try:

                self._conn = conn

                self._ensure_sqlite_extension()

                # Escape SQL string literals.
                safe_path = clean_path.replace("'", "''")

                conn.execute(
                    f"""
                    ATTACH '{safe_path}'
                    AS sqlite_db
                    (TYPE SQLITE, READ_ONLY);
                    """
                )

                conn.execute("USE sqlite_db;")

                return conn

            except Exception:

                self._conn = None
                conn.close()
                raise

        else:

            return duckdb.connect(
                clean_path,
                read_only=True,
                config=self._get_config()
            )

    # --------------------------------------------------
    # Switch database if necessary
    # --------------------------------------------------

    def _ensure_connection(
            self,
            db_path: str | None = None
    ):

        if self._closed:
            raise RuntimeError(
                "Database manager is closed."
            )

        if db_path is None:

            if self._conn is None:
                raise ValueError(
                    "No active database. "
                    "Pass db_path on the first call."
                )

            return

        target_path = self._normalize_path(db_path)

        # Same database: reuse existing connection.
        if (
                self._conn is not None
                and self._current_path == target_path
        ):
            return

        # Different database: close old connection.
        self._close_connection()

        # Open new connection.
        new_conn = self._open_new_connection(target_path)

        self._conn = new_conn
        self._current_path = target_path

    # --------------------------------------------------
    # Internal connection cleanup
    # --------------------------------------------------

    def _close_connection(self):

        if self._conn is not None:

            try:
                self._conn.close()

            finally:

                self._conn = None
                self._current_path = None

    # --------------------------------------------------
    # Database session
    # --------------------------------------------------

    @contextmanager
    def session(
            self,
            db_path: str | None = None
    ) -> Generator[duckdb.DuckDBPyConnection, None, None]:

        with self._lock:

            self._ensure_connection(db_path)

            cursor = self._conn.cursor()

            try:

                # Set SQLite catalog on the actual cursor
                if self._is_sqlite_file(self._current_path):
                    cursor.execute("USE sqlite_db;")

                yield cursor

            finally:
                cursor.close()

    # --------------------------------------------------
    # Execute SQL and return Pandas DataFrame
    # --------------------------------------------------

    def read_df(
            self,
            query: str,
            db_path: str | None = None,
            params: list[Any] | tuple[Any, ...] | None = None,
    ) -> pd.DataFrame:

        with self.session(db_path) as cur:
            if params is None:
                return cur.execute(query).df()

            return cur.execute(
                query,
                list(params)
            ).df()

    # --------------------------------------------------
    # Execute SQL and return Arrow table
    # --------------------------------------------------

    def read_arrow(
            self,
            query: str,
            db_path: str | None = None,
            params: list[Any] | tuple[Any, ...] | None = None,
    ):

        with self.session(db_path) as cur:
            if params is None:
                return cur.execute(
                    query
                ).fetch_arrow_table()

            return cur.execute(
                query,
                list(params)
            ).fetch_arrow_table()

    # --------------------------------------------------
    # Get current database path
    # --------------------------------------------------

    @property
    def current_path(self) -> str | None:

        with self._lock:
            return self._current_path

    # --------------------------------------------------
    # Close active connection
    # --------------------------------------------------

    def close(self):

        with self._lock:

            if self._closed:
                return

            try:

                self._close_connection()

            finally:

                self._closed = True

    # --------------------------------------------------
    # Reopen manager after close()
    # --------------------------------------------------

    def reopen(self):

        with self._lock:
            self._closed = False

    # --------------------------------------------------
    # Destructor
    # --------------------------------------------------

    def __del__(self):

        try:
            self.close()

        except Exception:
            pass


# ======================================================
# Global singleton instance
# ======================================================

duckdb_manager = SmartSyncReadOnlyDB(
    memory_limit="16GB",
    threads=8
)

# ======================================================
# Example
# ======================================================

if __name__ == "__main__":

    SQLITE_PATH = str(
        script_root / "mydbs" / "library.db"
    )

    try:
        # First call: open DuckDB.
        df1 = duckdb_manager.read_df(
            "SELECT COUNT(*) AS total FROM books",
            db_path=SQLITE_PATH
        )

        print(df1)

        # Same database: reuse connection.
        df2 = duckdb_manager.read_df(
            "SELECT * FROM books LIMIT 10"
        )

        print(df2)

    except Exception as err:

        print(f"Exceptions: {err}")

    finally:

        duckdb_manager.close()
