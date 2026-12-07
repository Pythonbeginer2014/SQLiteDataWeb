import asyncio
import json
import re
from pathlib import Path
from datasette import hookimpl
from datasette.database import Database

DB_FOLDER = Path("databases")
MANAGED_DBS: set[str] = set()
DB_CATEGORIES: dict[str, dict] = {}


def make_db_info(db_file: Path) -> tuple[str, str, str]:
    rel_path = db_file.relative_to(DB_FOLDER).with_suffix("")
    parts = rel_path.parts
    raw_name = "_".join(parts)
    db_name = re.sub(r"[^a-zA-Z0-9_-]", "_", raw_name)

    category = " / ".join(parts[:-1]) if len(parts) > 1 else "General"
    short_name = parts[-1]
    return db_name, category, short_name


def load_inspect_data(db_file: Path) -> dict | None:
    """
    Loads pre-calculated inspect data from 'foo.db.inspect.json'.
    """
    inspect_file = db_file.with_suffix(db_file.suffix + ".inspect.json")
    if not inspect_file.is_file():
        return None

    try:
        raw = json.loads(inspect_file.read_text(encoding="utf-8"))
        return next(iter(raw.values()), None)
    except Exception as e:
        print(f"Warning: Failed to read {inspect_file}: {e}")
        return None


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
            inspect_entry = load_inspect_data(db_file)
            if inspect_entry:
                if datasette.inspect_data is None:
                    datasette.inspect_data = {}
                datasette.inspect_data[db_name] = inspect_entry

            datasette.add_database(
                Database(
                    datasette,
                    path=str(db_file.resolve()),
                    is_mutable=False,
                ),
                name=db_name,
            )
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
def startup(datasette):
    sync_databases(datasette)

    async def watch_folder():
        while True:
            await asyncio.sleep(10)
            sync_databases(datasette)

    asyncio.create_task(watch_folder())
