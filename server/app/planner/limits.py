"""What someone can't or doesn't want to do today, and keeping all of it out (docs/DESIGN.md, "Limits").

`Limits` holds what's left out. `restrict` takes those moves out of the library before anything is picked, so no part of a
session and no swap can use them, and `broken` reads the finished plan and lists anything that got through. `read` turns
plain words ("no jogging, no lunges") into limits without the coach; what it can't read is left to the coach.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, replace

from .types import Library, Plan, Structure

UPPER_FOCI = ("upper", "core")
UPPER_SLOTS = frozenset({"horizontal_push", "vertical_pull", "row", "vertical_push", "accessory", "core"})
LEG_SLOTS = frozenset({"squat", "hinge", "single_leg", "glute", "carry"})

# Jumping, hopping, or quick feet. `burst` moves count too, whatever they are.
IMPACT = frozenset({"easy_skip", "wall_knee_drive", "groiner", "jump_squat", "burpee", "skater_jump", "star_jump",
                    "mountain_climber"})
RUNNING = frozenset({"easy_skip", "wall_knee_drive", "mountain_climber"})  # running on the spot
# Done sitting, lying, kneeling or on all fours, with no weight on the feet. A new move isn't seated until it's added.
SEATED = frozenset({
    "smith_bench_press", "powerblock_bench_press", "powerblock_incline_press", "smith_incline_press", "powerblock_fly",
    "powerblock_floor_press", "wide_grip_pulldown", "close_grip_pulldown", "neutral_grip_pulldown", "underhand_pulldown",
    "single_arm_cable_pulldown", "seated_cable_row", "chest_supported_row", "seated_powerblock_press",
    "smith_overhead_press", "arnold_press", "powerblock_z_press", "incline_powerblock_curl", "powerblock_skull_crusher",
    "crunch", "cable_crunch", "dead_bug", "hollow_hold", "powerblock_russian_twist", "prone_y_t_raise", "prone_w_pull",
    "trx_kneeling_fallout",  # the only TRX one: the rest stand, or hang the feet in the straps
    # warm-up
    "cat_cow", "all_fours_hip_circle", "all_fours_spine_rotation", "all_fours_leg_raise", "superman_lift", "elbow_circles",
    # stretches
    "childs_pose", "childs_pose_side_reach", "cross_body_shoulder", "overhead_triceps_stretch", "figure_four_glute", "cobra",
    "thread_the_needle", "side_lying_reach", "seated_back_round", "seated_straddle", "butterfly_side_reach",
    "ninety_ninety_stretch", "pigeon_stretch", "clasped_hands_chest", "overhead_reach", "upper_back_reach",
    "all_fours_quad_stretch", "side_lying_quad_stretch", "lying_hamstring_stretch", "seated_hamstring_stretch",
    "knee_to_chest", "knee_across_body", "seated_calf_stretch", "knees_to_chest", "seated_twist", "side_neck_stretch",
    "shoulder_rolls", "shoulder_shrugs", "chair_side_reach", "chair_chest_stretch", "chair_twist", "chair_leg_extension",
})
LEGS_IN_AN_UPPER_WARMUP = frozenset({"worlds_greatest_stretch", "inchworm"})
UPPER_STRETCHES = frozenset(f"cooldown/{r}" for r in ("chest", "back", "shoulders", "core"))
KNEELING = re.compile(r"kneel|all[- ]fours|knees under|hand and knee|down knee|knee down|back knee to|sit back on your heels",
                      re.I)
MARCH = "March in place"


@dataclass(frozen=True)
class Limits:
    no_running: bool = False        # no jog either, the warm-up's included; the bike is fine
    no_impact: bool = False         # no jumping or hopping
    seated: bool = False            # no weight on the feet
    upper: bool = False             # nothing for the legs
    cardio: str | None = None       # bike: all cardio there. none: no cardio at all
    avoid: tuple[str, ...] = ()     # exercise ids

    def __bool__(self) -> bool:
        return self != Limits()

    def __or__(self, other: Limits) -> Limits:
        """Both. Neither loosens the other."""
        return Limits(self.no_running or other.no_running, self.no_impact or other.no_impact, self.seated or other.seated,
                      self.upper or other.upper, self.cardio or other.cardio,
                      tuple(sorted({*self.avoid, *other.avoid})))

    @property
    def foci(self) -> tuple[str, ...]:
        return UPPER_FOCI if self.seated or self.upper else ("upper", "lower", "full", "core")

    @classmethod
    def load(cls, data: dict | None) -> Limits:
        """From a plan's options."""
        return cls(**{**data, "avoid": tuple(data["avoid"])}) if data else cls()

    def dump(self) -> dict:
        return asdict(self)


def excluded(lib: Library, lim: Limits) -> frozenset[str]:
    """Every move these limits leave out."""
    out = set(lim.avoid)
    for e in lib.exercises.values():
        jumps = e.id in IMPACT or "burst" in e.tags
        if e.slot == "warmup":
            arms = "upper" in e.tags and e.id not in LEGS_IN_AN_UPPER_WARMUP
        else:
            arms = e.slot in UPPER_SLOTS or bool(UPPER_STRETCHES & set(e.tags))
        if (lim.no_impact and jumps or lim.no_running and e.id in RUNNING or lim.seated and e.id not in SEATED
                or lim.upper and not arms):
            out.add(e.id)
    return frozenset(out)


def restrict(lib: Library, lim: Limits) -> Library:
    """The library without them. Banned moves are never picked, offered as a swap or shown to the coach."""
    return replace(lib, banned=lib.banned | excluded(lib, lim)) if lim else lib


def cardio_place(lim: Limits, usual: str, kit: frozenset[str] | None, asked: bool) -> tuple[str, str | None]:
    """(treadmill, bike, bodyweight or none; why it isn't the one they asked for). `asked`: they want a run or a walk."""
    bike = kit is None or "bike" in kit
    if lim.cardio == "none":
        return "none", None
    if lim.cardio == "bike" or lim.seated:
        if bike:
            return "bike", None
        why = "there's no bike there" if lim.cardio == "bike" else None
        return ("none" if lim.seated or lim.upper else usual), why
    if lim.upper and not asked:
        return "none", None
    return usual, None


def on_foot(lim: Limits, place: str) -> bool:
    """Cardio there has to be walking: no running, or no jumping where that's what cardio would be."""
    return place != "bike" and (lim.no_running or lim.no_impact and place == "bodyweight"
                                or lim.cardio == "bike")  # they wanted the bike and there isn't one: not a run instead


def broken(plan: Plan, lib: Library, lim: Limits) -> list[str]:
    """Everything in a finished plan that these limits rule out, its swaps included."""
    if not lim:
        return []
    gone, bad = excluded(lib, lim), []
    for part in plan.parts:
        for s in part.steps:
            bad += [i for i in (s.exercise_id, *(o.exercise_id for o in s.swap_options)) if i in gone]
            if s.type != "run":
                continue
            foot = s.mode != "bike"
            if (foot and (lim.seated or lim.no_running and (s.zone != "walk" or s.mode and s.name != MARCH))
                    or s.mode == "bodyweight" and lim.no_impact and s.name != MARCH or lim.cardio == "none"):
                bad.append(s.name)
    return bad


def say(lim: Limits, lib: Library) -> list[str]:
    """What's kept out, in plain words."""
    out = []
    if lim.no_running:
        out.append("No running or jogging, warm-up and cool-down included")
    if lim.no_impact:
        out.append("No jumping or hopping")
    if lim.seated:
        out.append("Only moves done sitting, lying or kneeling")
    if lim.upper:
        out.append("Nothing for the legs")
    if lim.cardio:
        out.append("Cardio only on the bike" if lim.cardio == "bike" else "No cardio")
    if names := [lib.get(i).name for i in lim.avoid if lib.get(i)]:
        out.append("Left out: " + ", ".join(names[:12]) + (f" and {len(names) - 12} more" if len(names) > 12 else ""))
    return out


# --------------------------------------------------------------------------- plain words

NOT = re.compile(r"\b(?:no|not|without|avoid(?:ing)?|skip(?:ping)?|remov(?:e|ing)|drop|exclud(?:e|ing)|leave out|cut out|"
                 r"take out|stay(?:ing)? off|keep(?:ing)? off|nothing|never|unable to|can ?not|(?:ca|wo|do|does|should|must)n'?t)\b",
                 re.I)
YES = re.compile(r"^\s*(?:just|only|use|do|keep|please|instead|with|but|walk(?:ing)?(?! lunge)|cycl\w*|seated|sitting|upper|i|she|he|they|"
                 r"is|are|ok\w*|fine)\b", re.I)
FILLER = frozenset("a an any anything everything something all the of or and to do doing done use using my her his their our exercise move movement work "
                   "thing kind type sort today please more at stuff that involve want".split())
RUN = re.compile(r"\b(?:run|runs|running|jog|jogs|jogging)\b(?! (?:out|late|low|into|behind|errand))", re.I)
JUMP = re.compile(r"\b(?:jump\w*|hop|hops|hopping|impact|plyo\w*|skipping rope|jump(?:ing)? rope)\b", re.I)
LOW_IMPACT = re.compile(r"\b(?:low|zero)[- ]impact\b", re.I)
SIT = re.compile(r"\b(?:only|just|all|everything|stay\w*|do)\b[\w ]{0,20}\b(?:seated|sitting|sat down|lying)\b|"
                 r"\b(?:seated|sitting|sitting down)\b[\w ]{0,20}\b(?:only|moves?|exercises?|workout)\b|"
                 r"\boff (?:my|her|his|their|the) (?:feet|foot)\b|\bnon[- ]?weight[- ]?bearing\b", re.I)
NO_STANDING = re.compile(r"\b(?:stand|standing|weight on|weight through|weight[- ]bearing|bear(?:ing)? weight|put(?:ting)? weight)\b",
                         re.I)
ARMS_ONLY = re.compile(r"\b(?:only|just)\b[\w ]{0,12}\bupper[- ]body\b|\bupper[- ]body\b[\w ]{0,12}\bonly\b", re.I)
LEGS = re.compile(r"^(?:leg|legs|lower[- ]body|lower body)$", re.I)
BIKE = re.compile(r"\b(?:on|use|using|only|just) (?:the |a |my )?(?:bike|peloton)\b|\b(?:bike|cycling) (?:only|instead|for)\b", re.I)
# An injury where the body lands. Without the coach to weigh it, nothing that pounds on it.
LANDS_ON = r"(?:foot|feet|toes?|ankles?|heels?|shins?|calf|calves|knees?|achilles|legs?|hips?)"
HURT = r"(?:br[oe]ke\w*|fractur\w*|sprain\w*|injur\w*|hurt\w*|pain\w*|sore|surgery|operation|torn|tore|strain\w*|stress|boot|cast)"
INJURY = re.compile(rf"\b{LANDS_ON}\b[^.;]{{0,30}}\b{HURT}\b|\b{HURT}\b[^.;]{{0,30}}\b{LANDS_ON}\b", re.I)


def find_moves(text: str, lib: Library) -> tuple[str, ...]:
    """The moves some words mean: a name ("goblet squat"), or a kind ("lunges", "planks", "anything overhead")."""
    from .structure import _words  # the same words it finds a lift by
    want = _words(text) - FILLER
    if not want:
        return ()
    if want == {"leg"}:
        return tuple(sorted(e.id for e in lib.exercises.values() if e.slot in LEG_SLOTS))
    found = {e.id for e in lib.exercises.values()
             if text.strip().lower() == e.id or want <= _words(e.name) or want <= _words(e.pattern)
             or want <= _words(e.slot.replace("_", " "))}
    if "overhead" in want and want <= {"overhead", "press", "pressing", "lift", "lifting"}:
        found |= {e.id for e in lib.exercises.values() if e.slot == "vertical_push" or "overhead" in e.name.lower()}
    if want <= {"kneel", "kneeling", "knee"} and re.search(r"kneel", text, re.I):
        found |= {e.id for e in lib.exercises.values() if KNEELING.search(" ".join((e.name, *e.cues)))}
    return tuple(sorted(found))


def read(text: str, lib: Library) -> tuple[Limits, bool]:
    """(the limits plain words name, whether that was all of it). Reads "no X, Y or Z" and a few set phrases."""
    lim, clear = Limits(), True
    for sentence in re.split(r"[.;\n!]|\bbut\b|\bthen\b", text.replace("’", "'")):
        if not sentence.strip():
            continue
        lim |= Limits(no_impact=bool(LOW_IMPACT.search(sentence)), upper=bool(ARMS_ONLY.search(sentence)))
        bits = NOT.split(LOW_IMPACT.sub(" ", sentence))
        # before the first "no": what they do want
        head, understood = bits[0], bool(LOW_IMPACT.search(sentence) or ARMS_ONLY.search(sentence))
        positive = [head]
        for bit in bits[1:]:
            wanted = False
            for n, item in enumerate(re.split(r",|/|\band\b|\bor\b|\bnor\b|\bplus\b", bit)):
                wanted = wanted or n > 0 and bool(YES.search(item) or BIKE.search(item) or SIT.search(item))
                if not item.strip(" .:-"):
                    continue
                if wanted:
                    positive.append(item)
                    continue
                item = re.split(r"\b(?:because|since|due to|until|while|for now)\b", item)[0]
                words = " ".join(w for w in item.split() if w.lower().strip(":,") not in FILLER)
                new = Limits(no_running=bool(RUN.search(item)), no_impact=bool(JUMP.search(item)),
                             seated=bool(NO_STANDING.search(item)), upper=bool(LEGS.match(words)),
                             cardio="none" if re.fullmatch(r"cardio|treadmill", words, re.I) else None)
                new = new or Limits(avoid=find_moves(words, lib))
                lim, understood = lim | new, understood or bool(new)
                clear = clear and bool(new)
        for item in positive:
            new = Limits(seated=bool(SIT.search(item)), cardio="bike" if BIKE.search(item) else None)
            if new.cardio:  # "no treadmill, use the bike"
                lim = replace(lim, cardio=None)
            lim, understood = lim | new, understood or bool(new)
            if item.strip(" ,:-") and not (new or ARMS_ONLY.search(sentence)) and len(item.split()) > 2:
                clear = False
        clear = clear and understood
    return lim, clear


def careful(text: str) -> Limits:
    """An injury where the body lands: no running or jumping, unless they asked for a run."""
    return Limits(no_running=True, no_impact=True) if INJURY.search(text) else Limits()


def run_asked(s: Structure) -> bool:
    """They asked for running itself, so a limit nobody spelled out doesn't take it away."""
    return s.run in ("steady", "intervals", "circuit") or bool(s.run_mph) or bool(s.run_mi and s.run != "walk")


def add_read(lim: Limits, found: Limits, s: Structure) -> Limits:
    """`lim` with what was read between the lines (the coach's reading, an injury). A run they asked for in so many words
    stays."""
    if run_asked(s):
        found = replace(found, no_running=False, cardio=None)
    return lim | found
