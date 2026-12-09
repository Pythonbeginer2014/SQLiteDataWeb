import asyncio
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
from pathlib import Path

from datasette import hookimpl
from datasette.database import Database
from datasette.permissions import PermissionSQL

BASE_DIR = Path(__file__).resolve().parent.parent
DB_FOLDER = BASE_DIR / "databases"
MANAGED_DBS: set[str] = set()
DB_CATEGORIES: dict[str, dict] = {}

READ_ACTIONS = ("view-instance", "view-database", "view-table", "view-query")
READ_SQL_ACTIONS = READ_ACTIONS + ("execute-sql",)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000
    )
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        _, salt, expected_hex = stored_hash.split("$", 2)
        dk = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000
        )
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


class EmptyCountResult:
    rows = [(0,)]

    def first(self):
        return (0,)

    def __iter__(self):
        return iter(self.rows)


def disable_count_queries(db: Database):
    if getattr(db, "_count_disabled", False):
        return
    orig_execute = db.execute

    async def fast_execute(
            sql,
            params=None,
            truncate=False,
            custom_time_limit=None,
            page_size=None,
            log_sql_errors=True,
    ):
        normalized = " ".join(sql.strip().lower().split())
        if normalized.startswith("select count(*) from "):
            return EmptyCountResult()
        return await orig_execute(
            sql,
            params=params,
            truncate=truncate,
            custom_time_limit=custom_time_limit,
            page_size=page_size,
            log_sql_errors=log_sql_errors,
        )

    async def fast_table_counts(limit=10):
        tables = await db.table_names()
        return {table: 0 for table in tables}

    db.execute = fast_execute
    db.table_counts = fast_table_counts
    db._count_disabled = True


def make_inspect_stub(db_file: Path | None) -> dict:
    if not db_file or not db_file.exists():
        return {"hash": "0-0", "size": 0, "tables": {}}

    stat = db_file.stat()
    tables = {}
    try:
        with sqlite3.connect(f"file:{db_file.resolve()}?mode=ro", uri=True) as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
            for (table_name,) in rows:
                info = conn.execute(f'PRAGMA table_info("{table_name}")').fetchall()
                tables[table_name] = {
                    "name": table_name,
                    "columns": [r[1] for r in info],
                    "primary_keys": [r[1] for r in info if r[5]],
                    "count": 0,
                    "hidden": False,
                    "fts_table": None,
                }
    except sqlite3.Error:
        pass

    return {
        "hash": f"{stat.st_size}-{int(stat.st_mtime)}",
        "size": stat.st_size,
        "tables": tables,
    }


def make_db_info(db_file: Path) -> tuple[str, str, str]:
    rel_path = db_file.relative_to(DB_FOLDER).with_suffix("")
    parts = rel_path.parts
    raw_name = "_".join(parts)
    db_name = re.sub(r"[^a-zA-Z0-9_-]", "_", raw_name)

    category = " / ".join(parts[:-1]) if len(parts) > 1 else "General"
    short_name = parts[-1]
    return db_name, category, short_name


def sync_databases(datasette):
    DB_FOLDER.mkdir(exist_ok=True)
    if getattr(datasette, "inspect_data", None) is None:
        datasette.inspect_data = {}

    found_files: dict[str, tuple[Path, str, str]] = {}
    for db_file in DB_FOLDER.rglob("*.db"):
        if db_file.is_file():
            db_name, category, short_name = make_db_info(db_file)
            found_files[db_name] = (db_file, category, short_name)

    for db_name, (db_file, category, short_name) in found_files.items():
        if db_name not in datasette.databases:
            db = Database(
                datasette,
                path=str(db_file.resolve()),
                is_mutable=False,
            )
            disable_count_queries(db)
            datasette.inspect_data[db_name] = make_inspect_stub(db_file)
            datasette.add_database(db, name=db_name)
            MANAGED_DBS.add(db_name)
        DB_CATEGORIES[db_name] = {
            "category": category,
            "short_name": short_name,
        }

    removed_dbs = MANAGED_DBS - set(found_files.keys())
    for db_name in list(removed_dbs):
        if db_name in datasette.databases:
            datasette.remove_database(db_name)
        if getattr(datasette, "inspect_data", None):
            datasette.inspect_data.pop(db_name, None)
        MANAGED_DBS.discard(db_name)
        DB_CATEGORIES.pop(db_name, None)

    datasette._db_categories = DB_CATEGORIES


def is_admin_actor(actor) -> bool:
    if not actor:
        return False
    return (
            actor.get("id") in ("root", "admin")
            or actor.get("role") == "admin"
            or bool(actor.get("is_admin"))
    )


async def check_admin(datasette, actor) -> bool:
    if not actor:
        return False
    if is_admin_actor(actor):
        return True
    return await datasette.allowed(action="permissions-debug", actor=actor)


@hookimpl
def permission_resources_sql(datasette, actor, action):
    if not actor:
        return None

    if is_admin_actor(actor):
        return PermissionSQL.allow(reason="Admin full access")

    if action not in READ_SQL_ACTIONS:
        return None

    subject_match_sql = """
        (subject_type = 'user' AND subject_value = :acl_user_id)
        OR (subject_type = 'role' AND subject_value = :acl_role)
        OR (subject_type = 'role' AND subject_value IN (
            SELECT role_name FROM dyn_user_roles WHERE user_id = :acl_user_id
        ))
    """
    params = {
        "acl_user_id": actor.get("id"),
        "acl_role": actor.get("role"),
    }

    if action == "view-instance":
        return PermissionSQL(
            source="db-access-manager",
            sql=f"""
                SELECT NULL AS parent, NULL AS child, 1 AS allow, 'Has DB access rule' AS reason
                WHERE EXISTS (
                    SELECT 1 FROM dyn_db_acl WHERE {subject_match_sql}
                )
            """,
            params=params,
        )

    sql_filter = "AND allow_sql = 1" if action == "execute-sql" else ""
    return PermissionSQL(
        source="db-access-manager",
        sql=f"""
            SELECT
                CASE WHEN db_name = '*' THEN NULL ELSE db_name END AS parent,
                NULL AS child,
                1 AS allow,
                'Granted ' || subject_type || ':' || subject_value AS reason
            FROM dyn_db_acl
            WHERE ({subject_match_sql})
            {sql_filter}
        """,
        params=params,
    )


@hookimpl
def extra_template_vars(template):
    if template == "index.html":
        return {"db_categories": DB_CATEGORIES}
    return {}


@hookimpl
def extra_body_script(template):
    if template in ("index.html", "database.html", "table.html"):
        return """
        (function() {
            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            let node;
            while ((node = walker.nextNode())) {
                if (node.nodeValue.includes("0 rows")) {
                    node.nodeValue = node.nodeValue
                        .replace(/\\s*\\(0 rows\\)/g, "")
                        .replace(/\\b0 rows\\b\\s*(where\\b)?/gi, "")
                        .replace(/^\\s*[·•,-]\\s*/, "");
                }
            }
        })();
        """
    return ""


@hookimpl
def startup(datasette):
    async def inner():
        if getattr(datasette, "inspect_data", None) is None:
            datasette.inspect_data = {}

        for db_name, db in datasette.databases.items():
            if db_name not in ("_internal", "_memory"):
                disable_count_queries(db)
                if db.path:
                    datasette.inspect_data[db_name] = make_inspect_stub(Path(db.path))

        sync_databases(datasette)

        internal_db = datasette.get_internal_database()
        await internal_db.execute_write(
            """
            CREATE TABLE IF NOT EXISTS dyn_db_acl (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject_type TEXT NOT NULL,
                subject_value TEXT NOT NULL,
                db_name TEXT NOT NULL,
                allow_sql INTEGER NOT NULL DEFAULT 1,
                UNIQUE(subject_type, subject_value, db_name)
            )
            """
        )
        await internal_db.execute_write(
            """
            CREATE TABLE IF NOT EXISTS dyn_roles (
                role_name TEXT PRIMARY KEY,
                description TEXT DEFAULT ''
            )
            """
        )
        await internal_db.execute_write(
            """
            CREATE TABLE IF NOT EXISTS dyn_users (
                user_id TEXT PRIMARY KEY,
                password_hash TEXT NOT NULL
            )
            """
        )
        await internal_db.execute_write(
            """
            CREATE TABLE IF NOT EXISTS dyn_user_roles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                role_name TEXT NOT NULL,
                UNIQUE(user_id, role_name)
            )
            """
        )

        # admin_pw = os.environ.get("ADMIN_PASSWORD")
        admin_pw = 'kai7820'
        if admin_pw:
            await internal_db.execute_write(
                """
                INSERT INTO dyn_users (user_id, password_hash)
                VALUES ('admin', ?)
                ON CONFLICT(user_id) DO UPDATE SET password_hash = excluded.password_hash
                """,
                [hash_password(admin_pw)],
            )
        else:
            existing = await internal_db.execute(
                "SELECT 1 FROM dyn_users WHERE user_id = 'admin'"
            )
            if not existing.first():
                await internal_db.execute_write(
                    "INSERT INTO dyn_users (user_id, password_hash) VALUES ('admin', ?)",
                    [hash_password("admin123")],
                )

        async def watch_loop():
            while True:
                await asyncio.sleep(10)
                sync_databases(datasette)

        asyncio.create_task(watch_loop())

    return inner
