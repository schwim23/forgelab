from __future__ import annotations

import os
from datetime import date, datetime
from functools import lru_cache
from typing import Literal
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

    # Signing in. Apple's token has to be for this app; "" turns Sign in with Apple off.
    apple_bundle_id: str = "com.schwim23.forgelab.app"

    # The iOS OAuth client id from Google Cloud; empty turns Google sign-in off.
    google_client_id: str = ""
    # Sign in as a made-up person with just a name, for tests. Never on a real server.
    auth_dev_login: bool = False
    # Who texts the phone codes: "fake" writes them to the server's log, "off" turns phone sign-in off.
    sms_sender: Literal["fake", "off"] = "fake"

    @field_validator("sms_sender", "auth_dev_login", mode="before")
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
