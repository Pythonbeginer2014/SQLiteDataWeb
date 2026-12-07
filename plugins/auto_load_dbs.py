import asyncio
import re
from pathlib import Path

from datasette import hookimpl
from datasette.database import Database

DB_FOLDER = Path("databases")
MANAGED_DBS: set[str] = set()
DB_CATEGORIES: dict[str, dict] = {}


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

    db.execute = fast_execute
    db._count_disabled = True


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

    found_files: dict[str, tuple[Path, str, str]] = {}
    for db_file in DB_FOLDER.rglob("*.db"):
        if db_file.is_file():
            db_name, category, short_name = make_db_info(db_file)
            found_files[db_name] = (db_file, category, short_name)

    # Attach newly added .db files
    for db_name, (db_file, category, short_name) in found_files.items():
        if db_name not in datasette.databases:
            db = Database(
                datasette,
                path=str(db_file.resolve()),
                is_mutable=False,
            )
            disable_count_queries(db)
            datasette.add_database(db, name=db_name)
            MANAGED_DBS.add(db_name)
        DB_CATEGORIES[db_name] = {
            "category": category,
            "short_name": short_name,
        }

    # Detach deleted .db files
    removed_dbs = MANAGED_DBS - set(found_files.keys())
    for db_name in list(removed_dbs):
        if db_name in datasette.databases:
            datasette.remove_database(db_name)
        if datasette.inspect_data:
            datasette.inspect_data.pop(db_name, None)
        MANAGED_DBS.discard(db_name)
        DB_CATEGORIES.pop(db_name, None)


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
            const toRemove = [];
            let node;
            while ((node = walker.nextNode())) {
                const text = node.nodeValue.trim();
                if (text === "0 rows" || text === "(0 rows)") {
                    toRemove.push(node.parentElement);
                } else if (node.nodeValue.includes("0 rows")) {
                    node.nodeValue = node.nodeValue
                        .replace(/\\s*\\(0 rows\\)/g, "")
                        .replace(/\\b0 rows\\b/g, "");
                }
            }
            toRemove.forEach(el => {
                if (el && el.tagName !== "BODY") el.remove();
            });
        })();
        """
    return ""


@hookimpl
def startup(datasette):
    for db in datasette.databases.values():
        disable_count_queries(db)

    sync_databases(datasette)

    async def watch_folder():
        while True:
            await asyncio.sleep(10)
            sync_databases(datasette)

    asyncio.create_task(watch_folder())
