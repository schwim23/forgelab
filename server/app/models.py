"""Tables: the first build's ten (docs/PLAN.md, "Data model"), plus body weight, coach reviews, and
the people who use the app and how they sign in."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Index, Integer, String,
    Text, UniqueConstraint, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, UserOwned


class User(Base):
    """Someone in the household. The first is the owner, who invites the others."""

    __tablename__ = "users"
    __table_args__ = (Index("users_one_owner", "is_owner", unique=True, postgresql_where=text("is_owner")),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    is_owner: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuthIdentity(Base):
    """Someone's Apple id, or a test login."""

    __tablename__ = "auth_identities"
    __table_args__ = (UniqueConstraint("provider", "subject", name="auth_identities_provider_subject"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    provider: Mapped[str] = mapped_column(String(16))   # apple | dev
    subject: Mapped[str] = mapped_column(String(255))   # Apple's own id for them
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuthSession(Base):
    """A signed-in phone. The token is stored only as a SHA-256 hash."""

    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    device: Mapped[str] = mapped_column(String(64), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Invite(Base):
    """A one-time code that lets one new person in, or the owner themselves. Stored only as a hash."""

    __tablename__ = "invites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str | None] = mapped_column(String(80), nullable=True)  # who it's for
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    for_owner: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # see app.owner_code
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    used_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuthNonce(Base):
    """A nonce handed out for an Apple sign-in, until it's used or runs out."""

    __tablename__ = "auth_nonces"

    nonce_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class OAuthClient(Base):
    """An AI client that registered itself with the MCP server. Claude normally doesn't need to: its id is a
    page it publishes (app/mcp_server/clients.py)."""

    __tablename__ = "oauth_clients"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    redirect_uris: Mapped[list] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OAuthGrant(Base):
    """One person letting one AI client read their training. Revoking it stops every token under it."""

    __tablename__ = "oauth_grants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    client_id: Mapped[str] = mapped_column(String(255))
    client_name: Mapped[str] = mapped_column(String(80))
    scopes: Mapped[list] = mapped_column(JSONB)
    resource: Mapped[str] = mapped_column(String(255))  # the MCP address its tokens are for
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OAuthToken(Base):
    """An access or refresh token, stored only as a hash. A used refresh token stays until it would have run
    out, so that using it again gives it away as copied."""

    __tablename__ = "oauth_tokens"
    __table_args__ = (CheckConstraint("kind in ('access', 'refresh')", name="oauth_tokens_kind"),)

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    grant_id: Mapped[int] = mapped_column(ForeignKey("oauth_grants.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(8))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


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


class ExercisePref(Base, UserOwned):
    __tablename__ = "exercise_prefs"
    __table_args__ = (CheckConstraint("state in ('favorite', 'banned')", name="exercise_prefs_state"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    exercise_id: Mapped[str] = mapped_column(ForeignKey("exercises.id"), primary_key=True)
    state: Mapped[str] = mapped_column(String(16))


class Setting(Base, UserOwned):
    __tablename__ = "settings"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True, autoincrement=False)
    pace_zones: Mapped[dict] = mapped_column(JSONB)  # zone -> [low_mph, high_mph]
    max_hr: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rest_weekday: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 0 = Monday
    units: Mapped[str] = mapped_column(String(16), default="imperial")
    goals: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")  # [] = not picked yet
    program: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)  # name, starts, ends, notes
    weekday_minutes: Mapped[int] = mapped_column(Integer, default=45, server_default="45")
    weekend_minutes: Mapped[int] = mapped_column(Integer, default=45, server_default="45")
    incline_pct: Mapped[int] = mapped_column(Integer, default=4, server_default="4")
    full_body_class: Mapped[str] = mapped_column(String(40), default="Group class", server_default="Group class")
    cardio_class: Mapped[str] = mapped_column(String(40), default="Cardio", server_default="Cardio")
    equipment_profile: Mapped[str] = mapped_column(String(40), default="home", server_default="home")
    # set by accepted coach suggestions, checked by the planner rules
    easy_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    resting: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")  # id -> until
    coach_prefer: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")  # id -> until


class PlanRow(UserOwned, Base):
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


class SessionRow(UserOwned, Base):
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


class SetLog(UserOwned, Base):
    __tablename__ = "set_logs"
    __table_args__ = (UniqueConstraint("user_id", "client_id", name="set_logs_user_client"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"), index=True)
    client_id: Mapped[str] = mapped_column(String(64))
    exercise_id: Mapped[str] = mapped_column(ForeignKey("exercises.id"), index=True)
    set_no: Mapped[int] = mapped_column(Integer)
    reps: Mapped[int] = mapped_column(Integer)
    weight_lb: Mapped[float | None] = mapped_column(Float, nullable=True)
    rir: Mapped[int | None] = mapped_column(Integer, nullable=True)
    logged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RunSegment(UserOwned, Base):
    __tablename__ = "run_segments"
    __table_args__ = (UniqueConstraint("user_id", "client_id", name="run_segments_user_client"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"), index=True)
    client_id: Mapped[str] = mapped_column(String(64))
    zone: Mapped[str] = mapped_column(String(16))
    distance_mi: Mapped[float] = mapped_column(Float)
    target_mph: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_mph: Mapped[float | None] = mapped_column(Float, nullable=True)  # what you said
    seconds: Mapped[int] = mapped_column(Integer)


class HrSummary(UserOwned, Base):
    __tablename__ = "hr_summaries"

    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sessions.id"), primary_key=True)
    avg_hr: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_hr: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kcal_active: Mapped[float | None] = mapped_column(Float, nullable=True)
    zone_seconds: Mapped[list] = mapped_column(JSONB, default=list)  # 5 values, zone 1..5


class OutsideSession(UserOwned, Base):
    __tablename__ = "outside_sessions"
    __table_args__ = (CheckConstraint("kind in ('alpha_fit', 'peloton')", name="outside_kind"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    kind: Mapped[str] = mapped_column(String(16))
    minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class BodyWeight(UserOwned, Base):
    __tablename__ = "body_weights"
    __table_args__ = (UniqueConstraint("user_id", "client_id", name="body_weights_user_client"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64))
    date: Mapped[date] = mapped_column(Date, index=True)
    lb: Mapped[float] = mapped_column(Float)


class HeartDay(UserOwned, Base):
    """One day's number from Apple Health: an average, a total or the highest (heart.HOW)."""

    __tablename__ = "heart_days"
    __table_args__ = (UniqueConstraint("user_id", "metric", "date", name="heart_days_user_metric_date"),
                      CheckConstraint("metric in ('resting_hr', 'hrv', 'vo2_max', 'avg_hr', 'max_hr', 'steps', 'active_kcal', "
                                      "'exercise_min', 'walk_run_mi', 'respiratory_rate', 'weight_lb')", name="heart_days_metric"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    metric: Mapped[str] = mapped_column(String(16))
    date: Mapped[date] = mapped_column(Date)
    value: Mapped[float] = mapped_column(Float)  # in heart.UNITS


class Activity(UserOwned, Base):
    """A workout in Apple Health, from any app or watch. Ours are there too: `own`."""

    __tablename__ = "activities"
    __table_args__ = (UniqueConstraint("user_id", "health_id", name="activities_user_health"),
                      Index("ix_activities_user_started", "user_id", "started_at"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    health_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))  # Apple Health's own id for it
    type: Mapped[str] = mapped_column(String(40))  # running, functional_strength_training...
    source: Mapped[str] = mapped_column(String(80))  # the app or watch that saved it
    own: Mapped[bool] = mapped_column(Boolean, default=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    seconds: Mapped[int] = mapped_column(Integer)  # pauses left out
    distance_mi: Mapped[float | None] = mapped_column(Float, nullable=True)
    kcal: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_hr: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_hr: Mapped[int | None] = mapped_column(Integer, nullable=True)


class CoachReview(UserOwned, Base):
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
    """An equipment profile: `home`, the household's own gym, or a travel one (hotel gym, room only ...)."""

    __tablename__ = "equipment_profiles"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # slug, e.g. "marriott-chicago"
    name: Mapped[str] = mapped_column(String(80))
    items: Mapped[dict] = mapped_column(JSONB)  # the checklist: see schemas.ProfileItems
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)  # in their own words; from an AI client so far
    # Everyone in the household can use a profile. An AI client may only replace one its own person made.
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())
