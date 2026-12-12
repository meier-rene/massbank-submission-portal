"""SQLite database address for the portal and Alembic."""
import os
from pathlib import Path

from sqlalchemy.engine import URL, make_url


def database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if url:
        parsed_url = make_url(url)
        if parsed_url.get_backend_name() != "sqlite":
            raise RuntimeError("DATABASE_URL must use SQLite, for example sqlite:///runtime/portal.sqlite3")
        if parsed_url.database and parsed_url.database != ":memory:":
            Path(parsed_url.database).parent.mkdir(parents=True, exist_ok=True)
        return url

    database_path = Path(os.getenv("RUNTIME_DIR", "runtime")) / "portal.sqlite3"
    database_path.parent.mkdir(parents=True, exist_ok=True)
    return URL.create("sqlite", database=database_path.as_posix()).render_as_string(hide_password=False)
