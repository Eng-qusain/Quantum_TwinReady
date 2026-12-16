"""First-run bootstrap: create dirs, schema, and (once) load fictional sample data."""
from __future__ import annotations

import logging

import config
from database.connection import BackupError, backup_database, get_engine, session_scope
from database.schema import init_db
from database.seed import is_seeded, seed_sample_data
from services.audit_service import log_action

log = logging.getLogger(__name__)


def bootstrap() -> None:
    config.ensure_dirs()
    engine = init_db(get_engine())
    if not is_seeded(engine):
        with session_scope(engine) as s:
            seed_sample_data(s)
        log.info("Sample data loaded")


def reset_with_sample(engine=None, allow_no_backup: bool = False) -> None:
    """Destructive: back up, drop ALL tables (including saved validation runs and settings), recreate, reseed. Caller must confirm first.

    Without an explicit ``engine`` (the real database) a backup is mandatory: if it cannot be made, ``BackupError`` is raised and nothing is
    deleted unless the caller passes ``allow_no_backup=True`` (the user said they have their own backup)."""
    if engine is None:
        try:
            backup_database()
        except BackupError:
            if not allow_no_backup:
                raise
    engine = init_db(engine or get_engine(), drop_first=True)
    with session_scope(engine) as s:
        seed_sample_data(s)
        log_action(s, "database_reset", "database", None, {"reseeded": True})
