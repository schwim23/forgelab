from __future__ import annotations

import os
from datetime import date, datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic_settings import BaseSettings, SettingsConfigDict

from . import __version__


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    database_url: str = "postgresql+psycopg://forgelab:forgelab@localhost:5432/forgelab"
    tz: str = "America/New_York"
    # Optional Claude API recap (M6). Off by default; the endpoint is a 501 stub in M1.
    recap_enabled: bool = False
    recap_model: str = ""
    anthropic_api_key: str = ""

    @property
    def version(self) -> str:
        sha = os.environ.get("GIT_SHA", "")
        return f"{__version__}+{sha[:7]}" if sha else __version__


@lru_cache
def get_settings() -> Settings:
    return Settings()


def local_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().tz)


def today() -> date:
    return datetime.now(local_tz()).date()


def local_date(ts: datetime) -> date:
    return ts.astimezone(local_tz()).date()
