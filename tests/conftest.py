import atexit
import os
import sys

os.environ["TWINREADY_NO_DOTENV"] = "1"          # tests must not read the developer's .env (set before config is first imported)
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Set TWINREADY_TEST_DATABASE_URL (e.g. postgresql+psycopg2://user:pw@localhost/db) to run the whole suite against PostgreSQL.
# Every engine then gets its own schema (search_path), so tests stay isolated exactly as the per-test SQLite files do.
PG_URL = os.environ.get("TWINREADY_TEST_DATABASE_URL")
_schemas: list[str] = []


def _drop_schemas() -> None:
    if PG_URL and _schemas:
        from sqlalchemy import create_engine, text
        eng = create_engine(PG_URL)
        for sch in _schemas:                                  # one transaction per schema: hundreds in one would exhaust max_locks_per_transaction
            with eng.begin() as c:
                c.execute(text(f'DROP SCHEMA IF EXISTS "{sch}" CASCADE'))
        eng.dispose()


atexit.register(_drop_schemas)


def fresh_database_url(tmp_path) -> str:
    """URL of a new, empty database: a SQLite file, or (when TWINREADY_TEST_DATABASE_URL is set) a new PostgreSQL schema."""
    if not PG_URL:
        return f"sqlite:///{tmp_path / 'test.db'}"
    from sqlalchemy import create_engine, text
    schema = "t_" + uuid.uuid4().hex[:12]
    admin = create_engine(PG_URL)
    with admin.begin() as c:
        c.execute(text(f'CREATE SCHEMA "{schema}"'))
    admin.dispose()
    _schemas.append(schema)
    return f"{PG_URL}{'&' if '?' in PG_URL else '?'}options=-csearch_path%3D{schema}"


def make_engine(tmp_path):
    from database import connection
    from database.connection import get_engine
    from database.schema import init_db
    url = fresh_database_url(tmp_path)
    if PG_URL and url not in connection._engines:
        # hundreds of short-lived test engines must not each hold pooled PostgreSQL connections (the server would run out of slots)
        from sqlalchemy import create_engine
        from sqlalchemy.pool import NullPool
        connection._engines[url] = create_engine(url, future=True, poolclass=NullPool)
    eng = get_engine(url)
    init_db(eng)
    return eng


def sqlite_only(reason="needs a SQLite file"):
    return pytest.mark.skipif(bool(PG_URL), reason=reason)


def make_seeded_engine(tmp_path):
    """A fresh SQLite database with the fictional sample data (usable outside fixtures, e.g. module-scoped fixtures)."""
    from database.connection import session_scope
    from database.seed import seed_sample_data
    eng = make_engine(tmp_path)
    with session_scope(eng) as s:
        seed_sample_data(s, tmp_path)
    return eng


@pytest.fixture()
def engine(tmp_path):
    return make_engine(tmp_path)


@pytest.fixture()
def seeded_engine(tmp_path):
    return make_seeded_engine(tmp_path)


def reset_app_process_state() -> None:
    """Forget the app's modules and Streamlit's process-wide caches so a new AppTest instance bootstraps its own (new) database."""
    import streamlit as st
    for name in [n for n in sys.modules if n == "config" or n.startswith(("database", "services", "modules"))]:
        del sys.modules[name]
    st.cache_resource.clear()
    st.cache_data.clear()


@pytest.fixture()
def preserve_app_modules():
    """Tests that purge the app's modules (to boot a fresh AppTest) must not leave later tests holding stale module objects: restore them afterwards."""
    prefixes = ("database", "services", "modules")
    saved = {n: mod for n, mod in sys.modules.items() if n == "config" or n.startswith(prefixes)}
    yield
    for n in [n for n in sys.modules if n == "config" or n.startswith(prefixes)]:
        del sys.modules[n]
    sys.modules.update(saved)
