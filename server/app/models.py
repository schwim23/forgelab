"""Tables: the first build's ten (docs/PLAN.md, "Data model"), plus body weight and coach reviews."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Integer, String,
    Text, func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class Exercise(Base):
    __tablename__ = "exercises"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    slot: Mapped[str] = mapped_column(String(32), index=True)
    station: Mapped[str] = mapped_column(String(32))
    equipment: Mapped[list] = mapped_column(JSONB, default=list)
    unilateral: Mapped[bool] = mapped_column(Boolean, default=False)
    rep_range: Mapped[list] = mapped_column(JSONB)  # [low, high]
    load_increment_lb: Mapped[float] = mapped_column(Float, default=0)
    cues: Mapped[list] = mapped_column(JSONB, default=list)
    measure: Mapped[str] = mapped_column(String(16), default="reps")  # reps | seconds | steps
    tags: Mapped[list] = mapped_column(JSONB, default=list)  # warm-up and stretch focus tags
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    pattern: Mapped[str] = mapped_column(String(40), default="", server_default="")
    compound: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class ExercisePref(Base):
    __tablename__ = "exercise_prefs"
    __table_args__ = (CheckConstraint("state in ('favorite', 'banned')", name="exercise_prefs_state"),)

    exercise_id: Mapped[str] = mapped_column(ForeignKey("exercises.id"), primary_key=True)
    state: Mapped[str] = mapped_column(String(16))


class Setting(Base):
    __tablename__ = "settings"
    __table_args__ = (CheckConstraint("id = 1", name="settings_single_row"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    pace_zones: Mapped[dict] = mapped_column(JSONB)  # zone -> [low_mph, high_mph]
    max_hr: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rest_weekday: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 0 = Monday
    units: Mapped[str] = mapped_column(String(16), default="imperial")
    # set by accepted coach suggestions, checked by the planner rules
    easy_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    resting: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")  # id -> until
    coach_prefer: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")  # id -> until


class PlanRow(Base):
    __tablename__ = "plans"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    plan_date: Mapped[date] = mapped_column(Date)
    focus: Mapped[str] = mapped_column(String(16))
    minutes: Mapped[int] = mapped_column(Integer)
    options: Mapped[dict] = mapped_column(JSONB)
    plan_json: Mapped[dict] = mapped_column(JSONB)
    seed: Mapped[int] = mapped_column(BigInteger)
    # which path built it: "rules" (POST /plans, or a coach fallback) or "ai" (coach picks)
    built_by: Mapped[str] = mapped_column(String(8), default="rules", server_default="rules")
    coach: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # reason, dropped picks, fallback


class SessionRow(Base):
    __tablename__ = "sessions"
    __table_args__ = (
        CheckConstraint("status in ('active', 'finished', 'abandoned')", name="sessions_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("plans.id"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active")
    effort_rpe: Mapped[int | None] = mapped_column(Integer, nullable=True)
    energy: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sore: Mapped[list] = mapped_column(JSONB, default=list)
    # Skip, swap and note events, each with its client_id so a retry never adds it twice.
    notes: Mapped[list] = mapped_column(JSONB, default=list)


class SetLog(Base):
    __tablename__ = "set_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"), index=True)
    client_id: Mapped[str] = mapped_column(String(64), unique=True)
    exercise_id: Mapped[str] = mapped_column(ForeignKey("exercises.id"), index=True)
    set_no: Mapped[int] = mapped_column(Integer)
    reps: Mapped[int] = mapped_column(Integer)
    weight_lb: Mapped[float | None] = mapped_column(Float, nullable=True)
    rir: Mapped[int | None] = mapped_column(Integer, nullable=True)
    logged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RunSegment(Base):
    __tablename__ = "run_segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"), index=True)
    client_id: Mapped[str] = mapped_column(String(64), unique=True)
    zone: Mapped[str] = mapped_column(String(16))
    distance_mi: Mapped[float] = mapped_column(Float)
    target_mph: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_mph: Mapped[float | None] = mapped_column(Float, nullable=True)  # what you said
    seconds: Mapped[int] = mapped_column(Integer)


class HrSummary(Base):
    __tablename__ = "hr_summaries"

    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"), primary_key=True)
    avg_hr: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_hr: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kcal_active: Mapped[float | None] = mapped_column(Float, nullable=True)
    zone_seconds: Mapped[list] = mapped_column(JSONB, default=list)  # 5 values, zone 1..5


class OutsideSession(Base):
    __tablename__ = "outside_sessions"
    __table_args__ = (CheckConstraint("kind in ('alpha_fit', 'peloton')", name="outside_kind"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    kind: Mapped[str] = mapped_column(String(16))
    minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class DeviceToken(Base):
    __tablename__ = "device_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BodyWeight(Base):
    __tablename__ = "body_weights"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), unique=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    lb: Mapped[float] = mapped_column(Float)


class CoachReview(Base):
    """A progress review: after a session (its headline is the M6 two-line recap) or weekly."""

    __tablename__ = "coach_reviews"
    __table_args__ = (CheckConstraint("kind in ('session', 'weekly')", name="coach_reviews_kind"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    kind: Mapped[str] = mapped_column(String(8))
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sessions.id"), nullable=True,
                                                         unique=True)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date, index=True)
    built_by: Mapped[str] = mapped_column(String(8))          # "ai" or "rules"
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fallback_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    body: Mapped[dict] = mapped_column(JSONB)                 # headline, improving, stalled, change
    suggestions: Mapped[list] = mapped_column(JSONB, default=list)  # checked by the rules


class EquipmentProfile(Base):
    """A travel equipment profile (hotel gym, room only ...). Home is built in, not a row."""

    __tablename__ = "equipment_profiles"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # slug, e.g. "marriott-chicago"
    name: Mapped[str] = mapped_column(String(80))
    items: Mapped[dict] = mapped_column(JSONB)  # the checklist: see schemas.ProfileItems
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())
