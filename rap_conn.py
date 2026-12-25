from contextlib import asynccontextmanager
from typing import AsyncGenerator
import rapsqlite

@asynccontextmanager
async def open_readonly_db(
    db_path: str,
    cache_size_kb: int = 1000000,       # ~1GB RAM cache
    mmap_size_bytes: int = 17179869184, # 16GB mmap I/O
) -> AsyncGenerator[rapsqlite.Connection, None]:
    """
    Async context manager that opens a tuned read-only rapsqlite connection
    and guarantees it closes when exiting the 'async with' block.
    """
    # Build read-only URI safely if a raw Windows path was passed
    if not db_path.startswith("file:"):
        normalized_path = db_path.replace("\\", "/")
        db_uri = f"file:{normalized_path}?mode=ro"
    else:
        db_uri = db_path

    conn = await rapsqlite.connect(db_uri)
    try:
        # Apply read-only performance tuning
        await conn.execute("PRAGMA query_only = ON;")
        await conn.execute(f"PRAGMA cache_size = -{abs(cache_size_kb)};")
        await conn.execute(f"PRAGMA mmap_size = {mmap_size_bytes};")
        await conn.execute("PRAGMA temp_store = MEMORY;")
        yield conn
    finally:
        # Always runs when leaving the block, even if an exception is raised
        await conn.close()
