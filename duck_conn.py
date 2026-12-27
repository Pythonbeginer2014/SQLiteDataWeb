import atexit
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator, Sequence
from urllib.parse import unquote, urlsplit

import duckdb
import pandas as pd

# pip install duckdb duckdb-core-ext-sqlite

script_root = Path(__file__).resolve().parent


class SmartSyncReadOnlyDB:
    """
    Optimized synchronous read-only database manager.

    Architecture:
        - One active database connection.
        - Thread-safe serialized SQL execution.
        - Persistent connection reuse.
        - Automatic database switching.
        - DuckDB and SQLite support.
        - SQLite databases attached READ_ONLY.

    Performance:
        - No cursor creation for every query.
        - Direct connection execution.
        - Configurable DuckDB execution threads.
        - Pandas and Arrow result support.
        - Parameterized SQL support.

    Thread safety:
        The RLock protects the complete database session,
        including database switching and SQL execution.

    Important:
        All SQL operations must go through this manager.
        Do not use the underlying connection outside session().
    """

    def __init__(
            self,
            memory_limit: str = "16GB",
            threads: int = 4,
            temp_directory: str = f"{script_root}\\duckdb_temp",
    ):

        self.memory_limit = memory_limit
        self.threads = threads
        self.temp_directory = temp_directory

        # Active database connection
        self._conn: duckdb.DuckDBPyConnection | None = None
        self._current_path: str | None = None
        self._is_sqlite = False

        # Thread synchronization
        self._lock = threading.RLock()

        # SQLite extension installation state
        self._sqlite_install_attempted = False

        # Lifecycle
        self._closed = False

        if self.threads < 1:
            raise ValueError("threads must be at least 1")

        if not self.memory_limit:
            raise ValueError("memory_limit cannot be empty")

        os.makedirs(
            self.temp_directory,
            exist_ok=True
        )

        atexit.register(self.close)

    # ==================================================
    # PATH NORMALIZATION
    # ==================================================

    @staticmethod
    def _normalize_path(db_path: str) -> str:
        clean = db_path.strip()
        if clean.lower().startswith("file:"):
            parsed = urlsplit(clean)
            if parsed.netloc and parsed.netloc.lower() != "localhost":
                clean = f"//{parsed.netloc}{parsed.path}"
            else:
                clean = unquote(parsed.path or parsed.netloc)

            # Handle Windows file:///C:/... URI
            if (
                    os.name == "nt"
                    and len(clean) >= 3
                    and clean[0] == "/"
                    and clean[2] == ":"
            ):
                clean = clean[1:]

        path = Path(clean).expanduser().resolve()

        return os.path.normcase(str(path))

    # ==================================================
    # DATABASE TYPE DETECTION
    # ==================================================

    @staticmethod
    def _is_sqlite_file(clean_path: str) -> bool:

        return clean_path.lower().endswith(
            (".sqlite", ".sqlite3", ".db")
        )

    # ==================================================
    # DUCKDB CONFIGURATION
    # ==================================================

    def _get_config(self) -> dict:
        return {
            "memory_limit": self.memory_limit,
            "threads": self.threads,
            "temp_directory": self.temp_directory,
        }

    # ==================================================
    # SQL STRING ESCAPING
    # ==================================================

    @staticmethod
    def _sql_literal(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    # ==================================================
    # SQLITE EXTENSION
    # ==================================================

    def _load_sqlite_extension(
            self,
            conn: duckdb.DuckDBPyConnection
    ) -> None:
        try:
            # Every new DuckDB connection must load
            # the extension independently.
            conn.execute("LOAD sqlite;")
        except duckdb.Error as load_error:
            if self._sqlite_install_attempted:
                raise RuntimeError(
                    "Unable to load DuckDB SQLite extension. "
                    "Check that the extension is installed "
                    "and compatible with this DuckDB version."
                ) from load_error

            try:
                # INSTALL is normally needed only once.
                conn.execute("INSTALL sqlite;")
                self._sqlite_install_attempted = True
                conn.execute("LOAD sqlite;")
            except Exception as install_error:
                raise RuntimeError(
                    "Unable to install/load the DuckDB SQLite "
                    "extension. Internet access may be required "
                    "for the initial installation."
                ) from install_error

    # ==================================================
    # OPEN NEW CONNECTION
    # ==================================================

    def _open_new_connection(
            self,
            clean_path: str
    ) -> duckdb.DuckDBPyConnection:
        if not os.path.isfile(clean_path):
            raise FileNotFoundError(
                f"Database file does not exist: {clean_path}"
            )
        config = self._get_config()

        # ----------------------------------------------
        # SQLite
        # ----------------------------------------------

        if self._is_sqlite_file(clean_path):
            conn = duckdb.connect(
                database=":memory:",
                config=config
            )

            try:
                self._load_sqlite_extension(conn)
                conn.execute(
                    f"""
                    ATTACH
                    {self._sql_literal(clean_path)}
                    AS sqlite_db
                    (TYPE SQLITE, READ_ONLY);
                    """
                )
                # Set default catalog on the actual
                # connection used by read_df().
                conn.execute("USE sqlite_db;")
                return conn
            except Exception:
                conn.close()
                raise

        # ----------------------------------------------
        # DuckDB
        # ----------------------------------------------

        return duckdb.connect(
            database=clean_path,
            read_only=True,
            config=config
        )

    # ==================================================
    # INTERNAL CONNECTION CLOSE
    # ==================================================

    def _close_connection(self) -> None:

        if self._conn is not None:
            conn = self._conn
            # Clear state first
            self._conn = None
            self._current_path = None
            self._is_sqlite = False

            conn.close()

    # ==================================================
    # ENSURE ACTIVE CONNECTION
    # ==================================================

    def _ensure_connection(
            self,
            db_path: str | None = None
    ) -> None:
        if self._closed:
            raise RuntimeError(
                "Database manager is closed. "
                "Call reopen() first."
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

        # Different database: close old connection FIRST.
        self._close_connection()

        # Open new connection.
        # If this fails, propagate the exception.
        new_conn = self._open_new_connection(target_path)
        self._conn = new_conn
        self._current_path = target_path
        self._is_sqlite = self._is_sqlite_file(target_path)

    # ==================================================
    # DATABASE SESSION
    # ==================================================

    @contextmanager
    def session(
            self,
            db_path: str | None = None
    ) -> Generator[duckdb.DuckDBPyConnection, None, None]:
        # Hold lock throughout the entire SQL operation.
        with self._lock:
            self._ensure_connection(db_path)
            # Directly yield the persistent connection.
            # No unnecessary cursor creation.
            yield self._conn

    # ==================================================
    # READ DATAFRAME
    # ==================================================

    def read_df(
            self,
            query: str,
            db_path: str | None = None,
            params: Sequence[Any] | None = None,
    ) -> pd.DataFrame:

        with self.session(db_path) as conn:
            if params is None:
                result = conn.execute(query)
            else:
                result = conn.execute(
                    query,
                    list(params)
                )
            return result.fetchdf()

    # ==================================================
    # READ ARROW TABLE
    # ==================================================

    def read_arrow(
            self,
            query: str,
            db_path: str | None = None,
            params: Sequence[Any] | None = None,
    ):
        with self.session(db_path) as conn:
            if params is None:
                result = conn.execute(query)
            else:
                result = conn.execute(
                    query,
                    list(params)
                )
            return result.fetch_arrow_table()

    # ==================================================
    # EXECUTE AND RETURN ONE VALUE
    # ==================================================

    def read_scalar(
            self,
            query: str,
            db_path: str | None = None,
            params: Sequence[Any] | None = None,
    ) -> Any:

        with self.session(db_path) as conn:
            if params is None:
                result = conn.execute(query)
            else:
                result = conn.execute(
                    query,
                    list(params)
                )
            row = result.fetchone()

            return row[0] if row else None

    # ==================================================
    # DATABASE INFORMATION
    # ==================================================

    @property
    def current_path(self) -> str | None:
        with self._lock:
            return self._current_path

    @property
    def is_sqlite(self) -> bool:
        with self._lock:
            return self._is_sqlite

    @property
    def is_connected(self) -> bool:
        with self._lock:
            return self._conn is not None and not self._closed

    # ==================================================
    # HEALTH CHECK
    # ==================================================

    def ping(self) -> bool:
        try:
            with self.session() as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except Exception:
            return False

    # ==================================================
    # CLOSE
    # ==================================================

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return

            try:
                self._close_connection()
            finally:
                self._closed = True

    # ==================================================
    # REOPEN
    # ==================================================

    def reopen(self) -> None:

        with self._lock:
            self._closed = False

    # ==================================================
    # CONTEXT MANAGER
    # ==================================================

    def __enter__(self):
        if self._closed:
            self.reopen()
        return self

    def __exit__(
            self,
            exc_type,
            exc_value,
            traceback
    ):
        self.close()


# ======================================================
# GLOBAL SINGLETON
# ======================================================

duckdb_manager = SmartSyncReadOnlyDB(
    memory_limit="16GB",
    threads=4,
)

# ======================================================
# EXAMPLE
# ======================================================

if __name__ == "__main__":
    SQLITE_PATH = str(
        script_root / "mydbs" / "library.db"
    )

    try:
        # First call: open DuckDB.
        df1 = duckdb_manager.read_df(
            "SELECT *  FROM books",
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
