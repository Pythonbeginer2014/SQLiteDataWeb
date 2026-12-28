from pathlib import Path
from typing import Any, Sequence

import duckdb

# pip install duckdb duckdb-core-ext-sqlite


script_root = Path(__file__).resolve().parent

def sqlite_to_df(
        db_path: str,
        query: str,
        params: Sequence[Any] | None = None,
        memory_limit: str = "4GB",
        threads: int = 4,
):
    """
    Execute a SQL query against a SQLite database
    and return the result as a Pandas DataFrame.

    Uses DuckDB with its SQLite extension.

    The DuckDB connection is automatically closed
    after the query completes.
    """

    db_path = str(
        Path(db_path).expanduser().resolve(strict=True)
    )

    if not Path(db_path).is_file():
        raise FileNotFoundError(db_path)

    config = {
        "memory_limit": memory_limit,
        "threads": threads,
    }

    conn = duckdb.connect(
        database=":memory:",
        config=config,
    )

    try:
        # Load SQLite extension.
        try:
            conn.execute("LOAD sqlite;")

        except duckdb.Error:
            conn.execute("INSTALL sqlite;")
            conn.execute("LOAD sqlite;")

        # Attach SQLite database in read-only mode.
        escaped_path = db_path.replace("'", "''")

        conn.execute(
            f"""
            ATTACH '{escaped_path}'
            AS sqlite_db
            (TYPE SQLITE, READ_ONLY);
            """
        )

        conn.execute("USE sqlite_db;")

        # Execute query.
        if params is not None:
            result = conn.execute(
                query,
                list(params),
            )
        else:
            result = conn.execute(query)

        return result.fetchdf()

    finally:
        conn.close()


if __name__ == "__main__":

    SQLITE_PATH = str(
        script_root / "mydbs" / "library.db"
    )

    try:
        # First call: open DuckDB.
        df1 = sqlite_to_df(
            query="SELECT COUNT(*) AS total FROM books",
            db_path=SQLITE_PATH
        )

        print(df1)

        # Same database: reuse connection.
        df2 = sqlite_to_df(
            query="SELECT * FROM books LIMIT 10",
            db_path=SQLITE_PATH
        )

        print(df2)

    except Exception as err:

        print(f"Exceptions: {err}")
