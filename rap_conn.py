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


class SmartReadOnlyDB:
    """
    Keeps a single tuned read-only rapsqlite connection open for the active database.
    Reuses it on repeated 'async with' calls, and only closes/reopens when the DB path changes.
    """

    def __init__(
        self,
        cache_size_kb: int = 1000000,       # ~1GB RAM cache
        mmap_size_bytes: int = 17179869184, # 16GB mmap I/O
    ):
        self.cache_size_kb = abs(cache_size_kb)
        self.mmap_size_bytes = mmap_size_bytes
        self._current_uri: str | None = None
        self._conn: rapsqlite.Connection | None = None
        self._lock = asyncio.Lock()

    def _normalize_uri(self, db_path: str) -> str:
        if db_path.startswith("file:"):
            return db_path
        normalized = db_path.replace("\\", "/")
        return f"file:{normalized}?mode=ro"

    async def _get_or_switch_conn(self, db_path: str) -> rapsqlite.Connection:
        target_uri = self._normalize_uri(db_path)

        # Fast path: return existing connection immediately with zero overhead
        if self._conn is not None and self._current_uri == target_uri:
            return self._conn

        # Slow path (locked): close old DB if switching files, then open the new one
        async with self._lock:
            if self._conn is not None and self._current_uri == target_uri:
                return self._conn

            if self._conn is not None:
                await self._conn.close()
                self._conn = None

            conn = await rapsqlite.connect(target_uri)
            await conn.execute("PRAGMA query_only = ON;")
            await conn.execute(f"PRAGMA cache_size = -{self.cache_size_kb};")
            await conn.execute(f"PRAGMA mmap_size = {self.mmap_size_bytes};")
            await conn.execute("PRAGMA temp_store = MEMORY;")

            self._conn = conn
            self._current_uri = target_uri
            return self._conn

    @asynccontextmanager
    async def session(self, db_path: str) -> AsyncGenerator[rapsqlite.Connection, None]:
        """Yields the cached connection (or switches DBs if db_path changed) without closing on exit."""
        conn = await self._get_or_switch_conn(db_path)
        yield conn
        # Intentionally does NOT close here so subsequent calls reuse the warm cache!

    async def close(self) -> None:
        """Call once at final application/script shutdown to release the active file handle."""
        async with self._lock:
            if self._conn is not None:
                await self._conn.close()
                self._conn = None
                self._current_uri = None

# Global singleton instance you can import anywhere
db_manager = SmartReadOnlyDB()

