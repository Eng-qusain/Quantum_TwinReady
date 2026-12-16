"""Validate the TWINREADY_* environment settings (Pydantic) so a typo gives a clear start-up message, not a traceback.

``python -m services.env_check`` prints the problems (exit code 1) or "environment OK".
"""
from __future__ import annotations

import os
import sys
from typing import Literal, Mapping

import config  # noqa: F401  (importing it loads the optional .env file, so the check sees the same settings as the app)
from pydantic import BaseModel, Field, ValidationError, field_validator

BOOL_WORDS = {"", "0", "1", "true", "false", "on", "off", "yes", "no"}


class EnvSettings(BaseModel):
    TWINREADY_DATABASE_URL: str | None = None
    TWINREADY_DATA_DIR: str | None = None
    TWINREADY_MAX_UPLOAD_MB: int = Field(25, ge=1, le=1024)
    TWINREADY_BACKUP_KEEP: int = Field(20, ge=1, le=1000)
    TWINREADY_LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    TWINREADY_AUTH: str = ""
    TWINREADY_PBKDF2_ITERATIONS: int = Field(600000, ge=1000, le=10_000_000)
    TWINREADY_ADMIN_PASSWORD: str | None = None

    @field_validator("TWINREADY_DATABASE_URL")
    @classmethod
    def _db(cls, v):
        if v and not (v.startswith("sqlite:///") or v.startswith(("postgresql://", "postgresql+psycopg2://"))):
            raise ValueError("must start with sqlite:/// or postgresql:// (or postgresql+psycopg2://)")
        return v

    @field_validator("TWINREADY_AUTH")
    @classmethod
    def _auth(cls, v):
        if v.strip().lower() not in BOOL_WORDS:
            raise ValueError("must be one of: 1, 0, true, false, on, off, yes, no")
        return v

    @field_validator("TWINREADY_LOG_LEVEL", mode="before")
    @classmethod
    def _level(cls, v):
        return v.strip().upper() if isinstance(v, str) else v


def check_environment(env: Mapping[str, str] | None = None) -> list[str]:
    """Return a list of human-readable problems (empty when the environment is usable). Secrets are never echoed."""
    env = os.environ if env is None else env
    raw = {k: env[k] for k in EnvSettings.model_fields if k in env}
    problems: list[str] = []
    try:
        EnvSettings.model_validate(raw)
    except ValidationError as exc:
        for e in exc.errors():
            name = str(e["loc"][0])
            shown = "(hidden)" if "PASSWORD" in name else repr(raw.get(name))
            problems.append(f"{name}: {e['msg'].removeprefix('Value error, ')} (got {shown})")
    return problems


if __name__ == "__main__":
    found = check_environment()
    print("\n".join(found) if found else "environment OK")
    sys.exit(1 if found else 0)
