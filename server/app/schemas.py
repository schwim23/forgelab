"""Request and response types. The plan itself is app.planner.types.Plan."""

from __future__ import annotations

import uuid
from datetime import date as Date
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, StringConstraints, field_validator, model_validator

from .planner.short import STYLES as SHORT_STYLES
from .planner.types import ZONES, Focus, Intensity, Plan, ShortStyle, Step, Zone

ClientId = Annotated[str, Field(min_length=1, max_length=64)]


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    db: Literal["ok", "error"]
    version: str
    build: int | None = Field(None, description="How many commits the server was built from. None if it doesn't know")
    commit: str | None = Field(None, description="The short git commit, with a + if it had uncommitted changes")


# --------------------------------------------------------------------------- account, household


def _no_control_characters(text: str) -> str:
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ValueError("no line breaks or control characters")
    return text


Plain = AfterValidator(_no_control_characters)
PersonName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80), Plain]


class IdentityOut(BaseModel):
    id: int
    created_at: datetime
    provider: Literal["apple", "dev"]


class MeOut(BaseModel):
    id: int
    name: str
    is_owner: bool
    identities: list[IdentityOut]


class MeUpdate(BaseModel):
    name: PersonName


class Providers(BaseModel):
    apple: bool
    dev: bool = Field(description="Test logins are on: never on a real server")


class NonceOut(BaseModel):
    nonce: str = Field(description="Give Apple its SHA-256 (hex); send the value back with the token")


class SignInBase(BaseModel):
    invite_code: str | None = Field(None, max_length=40, description="Needed the first time only")
    name: Annotated[str, Plain] | None = Field(None, max_length=80, description="Used if the invite has no name on it")
    device: Annotated[str, Plain] = Field("", max_length=64, description='e.g. "iPhone 17 Pro", for your list of phones')


class AppleIn(SignInBase):
    identity_token: str = Field(max_length=8192)
    nonce: str = Field(max_length=128)


class DevIn(SignInBase):
    login: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9-]+$")


class SignInOut(BaseModel):
    token: str = Field(description="Send as `Authorization: Bearer ...`. Shown only in this answer")
    me: MeOut


class PhoneSession(BaseModel):
    id: int
    device: str
    created_at: datetime
    last_used_at: datetime
    current: bool


class Member(BaseModel):
    id: int
    name: str
    is_owner: bool
    joined: datetime
    providers: list[str]


class InviteCreate(BaseModel):
    name: PersonName | None = Field(None, description="Who it's for; becomes their name in the app")


class InviteOut(BaseModel):
    id: int
    name: str | None
    created_at: datetime
    expires_at: datetime


class InviteMade(InviteOut):
    code: str = Field(description="Shown only in this answer, e.g. K7QMB-X2RTN")


class HouseholdOut(BaseModel):
    members: list[Member]
    invites: list[InviteOut] = Field(description="Unused and still good; codes are never shown again")


# --------------------------------------------------------------------------- settings


class PowerBlockOut(BaseModel):
    """Read only: the dumbbells of the `home` equipment profile."""

    max_lb: float = Field(description="Heaviest weight per dumbbell; suggestions never go above it")
    steps_lb: list[float] = Field(description="Weights the dumbbells can make, per dumbbell")


Goal = Literal["strength", "endurance", "calorie_burn"]
SessionMinutes = Literal[20, 30, 45, 60]
ClassName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40), Plain]


class Program(BaseModel):
    """The person's own training program: a name and dates, told to the coach. Optional."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60), Plain]
    starts: Date | None = None
    ends: Date | None = Field(None, description="Null for a program with no end")
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300), Plain] = ""

    @model_validator(mode="after")
    def _dates(self) -> Program:
        if self.starts and self.ends and self.ends < self.starts:
            raise ValueError("the program ends before it starts")
        return self


class SettingsOut(BaseModel):
    """Everything here is the signed-in person's own, except `equipment` and `powerblock`."""

    goals: list[Goal] = Field(description="Any mix; it sets how sessions are built and what the coach works toward")
    goals_set: bool = Field(description="False until they pick: ask before the first session")
    program: Program | None
    weekday_minutes: SessionMinutes = Field(description="Length suggested Monday to Friday")
    weekend_minutes: SessionMinutes
    incline_pct: int = Field(description="Treadmill grade for incline walks")
    full_body_class: str = Field(description="What they call the class logged as `alpha_fit`")
    cardio_class: str = Field(description="What they call the class logged as `peloton`")
    equipment_profile: str = Field(description="The profile to start from in Build; `home` if it's been deleted")
    body_weight_lb: float | None = Field(description="The latest one logged")
    pace_zones: dict[str, list[float]] = Field(
        description="Treadmill speeds in mph per zone: walk, easy, moderate, hard, sprint -> [low, high]")
    max_hr: int | None
    rest_weekday: int | None = Field(description="0 = Monday ... 6 = Sunday")
    units: str
    equipment: list[str] = Field(description="Equipment used by active moves (read only)")
    powerblock: PowerBlockOut
    favorites: list[str]
    banned: list[str]


class SettingsUpdate(BaseModel):
    """Every field is optional; only the fields you send change."""

    goals: list[Goal] | None = Field(None, min_length=1)
    program: Program | None = Field(None, description="Null removes it")
    weekday_minutes: SessionMinutes | None = None
    weekend_minutes: SessionMinutes | None = None
    incline_pct: int | None = Field(None, ge=0, le=15)
    full_body_class: ClassName | None = None
    cardio_class: ClassName | None = None
    equipment_profile: str | None = Field(None, max_length=40)
    body_weight_lb: float | None = Field(None, ge=50, le=700, description="Logged for today")
    pace_zones: dict[str, list[float]] | None = None
    max_hr: int | None = Field(None, ge=100, le=230)
    rest_weekday: int | None = Field(None, ge=0, le=6)
    units: Literal["imperial", "metric"] | None = None
    favorites: list[str] | None = None
    banned: list[str] | None = None

    @field_validator("pace_zones")
    @classmethod
    def _zones(cls, v: dict[str, list[float]] | None) -> dict[str, list[float]] | None:
        if v is None:
            return v
        for zone, rng in v.items():
            if zone not in ZONES:
                raise ValueError(f"unknown zone {zone!r}")
            if len(rng) != 2 or not (0 < rng[0] <= rng[1] <= 15):
                raise ValueError(f"zone {zone!r} needs [low, high] mph with low <= high")
        return v


# --------------------------------------------------------------------------- plans


HeartMetric = Literal["resting_hr", "hrv", "vo2_max"]  # what readiness and the coach use
DailyMetric = Literal["resting_hr", "hrv", "vo2_max", "avg_hr", "max_hr", "steps", "active_kcal", "exercise_min",
                      "walk_run_mi", "respiratory_rate", "weight_lb"]
Band = Literal["good", "fair", "low"]


class HeartDayIn(BaseModel):
    metric: DailyMetric
    date: Date = Field(ge=Date(2000, 1, 1), description="The day in the phone's time zone")
    value: float | None = Field(None, allow_inf_nan=False, description=(
        "The day's average, total or highest, in the unit GET /heart/daily gives. Without one, the day has no readings "
        "any more and is removed"))


class HeartDaysIn(BaseModel):
    days: list[HeartDayIn] = Field(min_length=1, max_length=1000)


class HeartDaysOut(BaseModel):
    saved: int
    removed: int
    skipped: int = Field(description="Days with a value no person has, or in the future: left out")


class ReadinessNumber(BaseModel):
    recent: float = Field(description="Average of the last 7 days")
    normal: float = Field(description="Their own average over the 30 days with readings before those")
    off: bool = Field(description="Past their normal, on the tiring side")


class ReadinessOut(BaseModel):
    """How recovered they are. Low makes a standard plan easier; no band changes nothing."""

    band: Band | None = Field(description="null without enough readings to say")
    reason: str = Field(description="One line, with the numbers")
    hrv: ReadinessNumber | None = Field(description="Heart rate variability (SDNN), ms")
    resting_hr: ReadinessNumber | None = Field(description="Beats a minute")


class HeartPoint(BaseModel):
    date: Date
    value: float


class HeartTrend(BaseModel):
    metric: HeartMetric
    unit: str
    points: list[HeartPoint] = Field(description="Oldest first; a day or week without readings is left out")


class HeartTrends(BaseModel):
    since: Date | None = Field(description="null: everything there is")
    step: Literal["day", "week"] = Field(description="week: each point is a week's average, dated its Monday")
    metrics: list[HeartTrend]


class DailyTrend(BaseModel):
    metric: DailyMetric
    unit: str
    how: Literal["average", "total", "highest"] = Field(description=(
        "What a day's number is. By week: the average of its days, or for highest the highest"))
    points: list[HeartPoint] = Field(description="Oldest first; a day or week without readings is left out")


class DailyStats(BaseModel):
    since: Date | None = Field(description="null: everything there is")
    until: Date
    step: Literal["day", "week"] = Field(description="week: each point is dated its Monday")
    metrics: list[DailyTrend]


class ActivityIn(BaseModel):
    id: uuid.UUID = Field(description="Apple Health's id for the workout")
    type: str = Field(description="running, functional_strength_training...")
    source: str = Field(description="The app or watch that saved it")
    own: bool = Field(False, description="Forge Lab saved it")
    started_at: AwareDatetime
    ended_at: AwareDatetime
    seconds: float = Field(description="How long, pauses left out")
    distance_mi: float | None = None
    kcal: float | None = Field(None, description="Active calories")
    avg_hr: float | None = None
    max_hr: float | None = None


class ActivitiesIn(BaseModel):
    added: list[ActivityIn] = Field(default_factory=list, max_length=200)
    deleted: list[uuid.UUID] = Field(default_factory=list, max_length=1000, description="No longer in Apple Health")


class ActivitiesSaved(BaseModel):
    saved: int
    removed: int
    skipped: int = Field(description="With impossible times: left out")


class ActivityOut(BaseModel):
    """A workout from Apple Health or Forge Lab. One that's in both is here once."""

    id: uuid.UUID
    type: str
    source: str = Field(description="The app or watch that recorded it")
    date: Date
    started_at: datetime
    ended_at: datetime
    minutes: int = Field(description="Pauses left out, if whatever recorded it keeps them")
    distance_mi: float | None
    kcal: float | None = Field(description="Active calories")
    avg_hr: int | None
    max_hr: int | None
    session_id: uuid.UUID | None = Field(description="The Forge Lab session, if it's one")
    focus: str | None = Field(description="That session's focus")


class ActivitiesOut(BaseModel):
    activities: list[ActivityOut] = Field(description="Newest first")
    more: bool = Field(description="There are older ones: ask again with `before` as the last one's started_at")


class RecommendationOut(BaseModel):
    date: Date
    focus: Focus
    minutes: int
    intensity: Intensity
    reason: str
    rest_day: bool
    legs_ready: bool
    readiness: ReadinessOut | None = None


class PlanRequest(BaseModel):
    focus: Focus
    minutes: Literal[20, 30, 45, 60]
    profile: str = Field("home", description="Equipment profile id from GET /profiles")
    run: bool = True
    run_distance_mi: Literal[0.25, 0.5] | None = Field(
        None, description="Distance per circuit run; default 0.5 Upper and Core, 0.25 Lower and Full")
    intensity: Intensity = "standard"
    use_readiness: bool = Field(True, description="Low readiness makes a standard session easier. false: not today")
    skip: list[str] = Field(default_factory=list, description="Exercise ids to leave out today")
    date: Date | None = Field(None, description="Defaults to today on Prometheus")
    seed: int | None = Field(None, description="Defaults to one derived from the date and options")


class ShortPlanRequest(BaseModel):
    """A ten-minute workout or five minutes of stretching, exact to the second."""

    kind: Literal["quick", "stretch"]
    style: ShortStyle | None = Field(
        None, description="quick: strength, bursts or circuit, by default the one for their goals. stretch: primer, "
                          "cooldown or reset, by default the one for the moment (docs/DESIGN.md, \"Short sessions\")")
    bursts_on: Literal["cardio", "floor"] | None = Field(
        None, description="bursts: the profile's treadmill or bike, or floor moves. They take turns by default")
    profile: str = Field("home", description="Equipment profile id from GET /profiles")
    skip: list[str] = Field(default_factory=list, description="Exercise ids to leave out today")
    date: Date | None = Field(None, description="Defaults to today on Prometheus")
    seed: int | None = Field(None, description="Defaults to one derived from the date and options")

    @model_validator(mode="after")
    def _style_of_its_kind(self) -> ShortPlanRequest:
        if self.style and self.style not in SHORT_STYLES[self.kind]:
            raise ValueError(f"a {self.kind} session is {', '.join(SHORT_STYLES[self.kind])}")
        return self


class PlanOut(BaseModel):
    id: uuid.UUID
    plan_date: Date
    seed: int
    created_at: datetime
    warnings: list[str] = Field(default_factory=list)
    built_by: Literal["rules", "ai"] = Field(
        "rules", description='"ai" when the coach picked the focus and moves, "rules" otherwise')
    coach: dict | None = Field(None, description="Coach-built plans: reason, picks used and "
                               "dropped, or why it fell back to the rules")
    name: str | None = Field(None, description="What it's called, if an AI app saved it")
    saved_by: str | None = Field(None, description="The AI app that saved it, such as Claude. None if none did, or it "
                                 "gave no name")
    profile: str = Field("home", description="The equipment profile it was built for")
    plan: Plan


class SwapRequest(BaseModel):
    item_id: str = Field(description='"<part index>.<step index>" in the plan JSON, e.g. "1.0"')


class SwapOut(BaseModel):
    item_id: str
    options: list[Step]


# --------------------------------------------------------------------------- sessions


class SessionCreate(BaseModel):
    plan_id: uuid.UUID
    id: uuid.UUID | None = Field(
        None, description="Optional client-made id, so a session started offline keeps its id")
    started_at: datetime | None = None


class SessionOut(BaseModel):
    id: uuid.UUID
    plan_id: uuid.UUID
    started_at: datetime
    status: str


class _Event(BaseModel):
    client_id: ClientId
    at: datetime | None = None


class SetEvent(_Event):
    type: Literal["set"]
    exercise_id: str
    set_no: int = Field(ge=1)
    reps: int = Field(ge=0, le=500)
    weight_lb: float | None = Field(None, ge=0, le=1000)
    rir: int | None = Field(None, ge=0, le=10)


class RunEvent(_Event):
    type: Literal["run"]
    zone: Zone
    distance_mi: float = Field(ge=0, le=10)
    target_mph: float | None = Field(None, ge=0, le=15)
    actual_mph: float | None = Field(None, ge=0, le=15)
    seconds: int = Field(ge=0, le=36000)


class SkipEvent(_Event):
    type: Literal["skip"]
    item_id: str | None = None
    exercise_id: str | None = None


class SwapEvent(_Event):
    type: Literal["swap"]
    item_id: str | None = None
    from_exercise_id: str
    to_exercise_id: str


class NoteEvent(_Event):
    type: Literal["note"]
    text: str = Field(min_length=1, max_length=2000)


Event = Annotated[SetEvent | RunEvent | SkipEvent | SwapEvent | NoteEvent, Field(discriminator="type")]


class EventsIn(BaseModel):
    events: list[Event] = Field(max_length=500)


class EventsOut(BaseModel):
    accepted: int
    duplicates: int


class HrIn(BaseModel):
    avg_hr: int | None = Field(None, ge=30, le=250)
    max_hr: int | None = Field(None, ge=30, le=250)
    kcal_active: float | None = Field(None, ge=0, le=5000)
    zone_seconds: list[int] = Field(default_factory=lambda: [0] * 5, min_length=5, max_length=5)


class FinishIn(BaseModel):
    ended_at: datetime | None = None
    effort_rpe: int | None = Field(None, ge=1, le=10)
    energy: int | None = Field(None, ge=1, le=5)
    sore: list[str] = Field(default_factory=list)
    hr: HrIn | None = None


class Best(BaseModel):
    exercise_id: str
    name: str
    weight_lb: float
    reps: int
    previous_best_lb: float


class NextWeight(BaseModel):
    exercise_id: str
    name: str
    weight_lb: float | None
    reps_low: int
    reps_high: int
    progressed: bool
    at_max: bool = Field(False, description="PowerBlock move at the dumbbells' max: add reps, not weight")


class FinishOut(BaseModel):
    session_id: uuid.UUID
    new_bests: list[Best]
    next_weights: list[NextWeight]


# --------------------------------------------------------------------------- outside, history


class OutsideIn(BaseModel):
    date: Date
    kind: Literal["alpha_fit", "peloton"] = Field(
        description="alpha_fit: a hard full-body class; peloton: a cardio class")
    minutes: int | None = Field(None, ge=1, le=300)
    notes: str | None = Field(None, max_length=2000)


class OutsideOut(OutsideIn):
    id: int


class SetOut(BaseModel):
    reps: int
    weight_lb: float | None
    rir: int | None


class MoveDay(BaseModel):
    date: Date
    sets: list[SetOut]


class MoveHistory(BaseModel):
    exercise_id: str
    name: str
    last_date: Date
    best_weight_lb: float | None
    days: list[MoveDay]


class HistorySession(BaseModel):
    id: uuid.UUID
    date: Date
    focus: str
    plan_minutes: int
    minutes: int | None
    status: str
    sets: int
    total_weight_lb: float
    run_mi: float
    avg_hr: int | None
    kcal_active: float | None
    effort_rpe: int | None
    energy: int | None


class HistoryOut(BaseModel):
    sessions: list[HistorySession]
    outside: list[OutsideOut]
    moves: list[MoveHistory]


# --------------------------------------------------------------------------- coach (M6)

SoreArea = Literal["legs", "glutes", "lower_back", "upper_back", "chest", "shoulders", "arms", "core"]


class CoachStatus(BaseModel):
    enabled: bool = Field(description="COACH_ENABLED and a key are both set")
    model: str | None = Field(None, description="COACH_MODEL (or the default) when enabled")
    reason: str | None = Field(None, description="Why the coach is off, when it is")


class DayRequest(BaseModel):
    """How the day looks. The coach picks focus and moves from the catalog; the rules check
    and build. Without the coach, the same request gets a plain rules plan."""

    minutes: Literal[20, 30, 45, 60]
    profile: str = Field("home", description="Equipment profile id from GET /profiles")
    focus: Focus | Literal["any"] = "any"
    energy: int | None = Field(None, ge=1, le=5)
    soreness: list[SoreArea] = Field(default_factory=list)
    notes: str = Field("", max_length=300, description="Anything else, in your words")
    run: bool = True
    use_readiness: bool = Field(True, description="Low readiness makes a standard session easier. false: not today")
    date: Date | None = None


class SuggestionOut(BaseModel):
    kind: Literal["add_weight", "swap_move", "easier_week"]
    exercise_id: str = ""
    replacement_id: str = ""
    why: str = ""
    status: Literal["valid", "rejected", "accepted", "dismissed"]
    rule: str = Field(description="What the planner rules said about it")
    weight_lb: float | None = None


class ReviewOut(BaseModel):
    id: int
    kind: Literal["session", "weekly"]
    session_id: uuid.UUID | None
    period_start: Date
    period_end: Date
    created_at: datetime
    built_by: Literal["ai", "rules"]
    model: str | None
    fallback_reason: str | None
    headline: str = Field(description="Two short lines; the session recap")
    improving: list[str]
    stalled: list[str]
    change: list[str]
    heart: list[str] = Field(default_factory=list, description="Weekly reviews: VO2 max, resting heart rate and HRV, a line each")
    suggestions: list[SuggestionOut]


class BodyWeightIn(BaseModel):
    client_id: ClientId
    date: Date
    lb: float = Field(ge=50, le=700)


class BodyWeightOut(BaseModel):
    date: Date
    lb: float



# --------------------------------------------------------------------------- equipment profiles


class DumbbellRange(BaseModel):
    min_lb: float = Field(5, ge=1, le=50)
    max_lb: float = Field(ge=5, le=150)
    step_lb: Literal[2.5, 5, 10] = 5
    steps_lb: list[float] | None = Field(None, min_length=1, max_length=60, description=(
        "The exact weights, for dumbbells that don't go up evenly; used instead of step_lb"))

    @field_validator("max_lb")
    @classmethod
    def _max_over_min(cls, v, info):
        lo = info.data.get("min_lb", 5)
        if v < lo:
            raise ValueError("max_lb must be at least min_lb")
        return v

    @field_validator("steps_lb")
    @classmethod
    def _steps_in_range(cls, v, info):
        if v is None:
            return v
        v, lo, hi = sorted(set(v)), info.data.get("min_lb"), info.data.get("max_lb")
        if None not in (lo, hi) and (v[0] != lo or v[-1] != hi):
            raise ValueError("steps_lb must run from min_lb to max_lb")
        return v


class ProfileItems(BaseModel):
    """The checklist. Bodyweight is always available."""

    gear: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=20, description="What it is, by name; for reading, the planner uses the rest")
    dumbbells: DumbbellRange | None = None
    cable: bool = Field(False, description="Cable machine or functional trainer, with a bar")
    smith: bool = False
    treadmill: bool = False
    bike: bool = Field(False, description="Any stationary bike")
    bench: Literal["none", "flat", "adjustable"] = "none"
    bands: bool = False
    trx: bool = Field(False, description="TRX or other suspension straps, with somewhere to anchor them")


class ProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    items: ProfileItems


class ProfileOut(BaseModel):
    id: str
    name: str
    kind: Literal["home", "travel"]
    items: ProfileItems | None = Field(description="null only if home has never been saved: every move is used but the TRX ones")
    cardio: Literal["treadmill", "bike", "bodyweight"]
    coverage: dict[str, int] = Field(description="Usable moves per training slot; 0 = a gap")


class DescribeIn(BaseModel):
    text: str = Field(min_length=3, max_length=1500, description="The gym in your own words")
    name: str | None = Field(None, max_length=80)


class DescribeOut(BaseModel):
    """A draft checklist to confirm (and fix) before saving with PUT /profiles/{id}."""

    name: str
    items: ProfileItems
    built_by: Literal["ai", "rules"]
    fallback_reason: str | None = None
    unclear: list[str] = Field(default_factory=list, description="Things mentioned that didn't map")
    coverage: dict[str, int]


class ExercisePhotosOut(BaseModel):
    version: str = Field(description="Changes when any move's photos do; a copy kept from another version is out of date")
    exercises: list[str] = Field(description="The moves with photos. Get each one's pose 0 and pose 1; show them in turn")
    ai: list[str] = Field(default_factory=list, description="Moves with two AI-made images instead, got the same way. Label them as that")
