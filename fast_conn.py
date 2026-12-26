from contextlib import asynccontextmanager
from typing import AsyncGenerator
from fastapi import FastAPI, Depends, HTTPException
from sqlalchemy import event, select, Integer, String
from sqlalchemy.ext.asyncio import (
    create_async_engine,
    async_sessionmaker,
    AsyncSession,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# 1. Read-Only SQLite URI for aiosqlite on Windows
DB_URL = "sqlite+aiosqlite:///file:D:/data/your_database.sqlite?mode=ro&uri=true"

engine = create_async_engine(
    DB_URL,
    echo=False,
    # Cap pool_size so multiple FastAPI workers don't multiply RAM usage
    pool_size=2,
    max_overflow=2,
    connect_args={"uri": True},
)

# 2. Automatically apply read-only performance PRAGMAs when aiosqlite opens a connection
@event.listens_for(engine.sync_engine, "connect")
def set_sqlite_pragmas(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA query_only = ON;")
    cursor.execute("PRAGMA cache_size = -500000;")      # ~500MB RAM cache per pooled connection
    cursor.execute("PRAGMA mmap_size = 17179869184;")   # Maps up to 16GB of the DB file into OS RAM
    cursor.execute("PRAGMA temp_store = MEMORY;")       # Keeps GROUP BY / ORDER BY sorts in RAM
    cursor.close()

# 3. Async Session Factory
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

# 4. SQLAlchemy ORM Models
class Base(DeclarativeBase):
    pass

class Book(Base):
    __tablename__ = "books"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String)
    category: Mapped[str] = mapped_column(String)

# 5. FastAPI Lifespan (closes all pooled connections cleanly on shutdown)
@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await engine.dispose()

app = FastAPI(lifespan=lifespan)

# 6. AsyncSession Context Manager Dependency for FastAPI Routes
async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session

# 7. FastAPI Endpoints
@app.get("/books/{book_id}")
async def read_book(book_id: int, db: AsyncSession = Depends(get_db)):
    stmt = select(Book).where(Book.id == book_id)
    result = await db.execute(stmt)
    book = result.scalar_one_or_none()

    if book is None:
        raise HTTPException(status_code=404, detail="Book not found")

    return {"id": book.id, "title": book.title, "category": book.category}

@app.get("/books/category/{category}")
async def read_books_by_category(
    category: str,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Book).where(Book.category == category).limit(limit)
    result = await db.execute(stmt)
    books = result.scalars().all()
    return [{"id": b.id, "title": b.title} for b in books]




from contextlib import asynccontextmanager

# Convert the async generator get_db into a usable async context manager
get_db_context = asynccontextmanager(get_db)

async def my_normal_async_function(book_id: int):
    async with get_db_context() as db:
        stmt = select(Book).where(Book.id == book_id)
        result = await db.execute(stmt)
        book = result.scalar_one_or_none()
        return book
    # <-- Automatically finishes get_db() and closes the session here!
