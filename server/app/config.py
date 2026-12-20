from __future__ import annotations

import os
from datetime import date, datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic import AliasChoices, Field, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from . import __version__


DEFAULT_COACH_MODEL = "claude-opus-5-5"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    database_url: str = "postgresql+psycopg://forgelab:forgelab@localhost:5432/forgelab"
    tz: str = "America/New_York"
    # AI coach (M6): the only code that calls the Claude API. Off by default; with it off, or
    # with no key, every coach feature uses the plain rules. RECAP_* are the M1 names.
    coach_enabled: bool = Field(False, validation_alias=AliasChoices("COACH_ENABLED", "RECAP_ENABLED"))
    coach_model: str = Field("", validation_alias=AliasChoices("COACH_MODEL", "RECAP_MODEL"))
    coach_effort: str = "medium"          # low | medium | high
    coach_timeout_s: float = 25.0
    coach_weekly_hour: int = 18           # Sunday weekly review from this hour; -1 turns it off
    anthropic_api_key: str = ""

    # Where `make photos` puts the exercise photos (photos.py). Missing or empty, no move has any.
    photos_dir: str = "/photos"

    # Signing in. Apple's token has to be for this app; "" turns Sign in with Apple off.
    apple_bundle_id: str = "com.schwim23.forgelab.app"

    # Sign in as a made-up person with just a name, for tests. Never on a real server.
    auth_dev_login: bool = False

    @field_validator("auth_dev_login", mode="before")
    @classmethod
    def _empty_is_default(cls, v: object, info: ValidationInfo) -> object:
        return cls.model_fields[info.field_name].default if v == "" else v

    @property
    def coach_model_id(self) -> str:
        return self.coach_model or DEFAULT_COACH_MODEL

    @property
    def coach_ready(self) -> bool:
        return self.coach_enabled and bool(self.anthropic_api_key)

    @property
    def version(self) -> str:
        return f"{__version__}+{self.commit}" if self.commit else __version__

    # Put in the image by `make` (Makefile, Dockerfile), so the phone can say if it's on another version.
    @property
    def commit(self) -> str | None:
        """The short commit, with a + if it was built with changes that weren't committed."""
        return os.environ.get("GIT_SHA") or None

    @property
    def build(self) -> int | None:
        """How many commits there are up to that one."""
        n = os.environ.get("GIT_BUILD", "")
        return int(n) if n.isdecimal() else None


@lru_cache
def get_settings() -> Settings:
    return Settings()


def local_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().tz)


def today() -> date:
    return datetime.now(local_tz()).date()


def local_date(ts: datetime) -> date:
    return ts.astimezone(local_tz()).date()
