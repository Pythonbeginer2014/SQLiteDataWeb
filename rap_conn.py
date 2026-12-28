import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator

import pandas as pd
import rapsqlite

script_root = Path(__file__).resolve().parent

# Default SQLite configuration
CACHE_SIZE_KB = 1000_000
MMAP_SIZE_BYTES = 2_147_483_648
BUSY_TIMEOUT = 10.0


@asynccontextmanager
async def rap_conn(
        db_path: str | Path,
) -> AsyncGenerator[rapsqlite.Connection, None]:
    path = Path(db_path).expanduser().resolve(strict=True)

    if not path.is_file():
        raise FileNotFoundError(path)

    uri = f"{path.as_uri()}?mode=ro"

    conn = await rapsqlite.connect(
        uri,
        timeout=BUSY_TIMEOUT,
        pragmas={
            "query_only": True,
            "cache_size": f"-{CACHE_SIZE_KB}",
            "mmap_size": str(MMAP_SIZE_BYTES),
            "temp_store": "MEMORY",
        },
    )
    try:
        yield conn

    finally:
        await conn.close()


async def run_main():
    SQLITE_PATH = str(
        script_root / "mydbs" / "library.db"
    )
    async with rap_conn(SQLITE_PATH) as conn:
        # cursor = await conn.execute(
        #     "SELECT * FROM books LIMIT 1000"
        # )
        # rows = await cursor.fetchall()
        # print(rows)

        cursor = await conn.execute(
            "SELECT * FROM books LIMIT 1000"
        )

        rows = await cursor.fetchall()

        columns = [
            col[0] for col in cursor.description
        ]

        df = pd.DataFrame(rows, columns=columns)

        print(df.head(10))


if __name__ == '__main__':
    asyncio.run(run_main())
