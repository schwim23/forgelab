"""Write shared/openapi.json and docs/api.md from the FastAPI app (make openapi)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .main import app

API_NOTES = """
## Conventions

- **Auth.** Every endpoint except `GET /health` and signing in needs `Authorization: Bearer <token>`.
  A missing, unknown or revoked token gets `401`. Signing in gives a token; one from
  `python -m app.tokens create <name>` on Prometheus signs in as the owner. Both are stored hashed.
- **Signing in.** `GET /auth/providers` says what's on. Apple and Google: get a nonce from
  `POST /auth/nonce`, give Apple its SHA-256 (hex) or Google the value itself, and send the provider's
  token back with the nonce. Phone: `POST /auth/phone/start`, then
  `/auth/phone/verify` with the code and the `request_id` that start answered. Someone new
  gets `403` without a good `invite_code`; the same token or code can be sent again with one. `link:
  true` with a bearer token adds that way of signing in to the account you're in.
- **Whose data.** Everything is the signed-in person's own, except equipment profiles and the
  exercise catalog, which are the household's. Someone else's id is a `404`.
- **Settings and goals.** `GET /settings` is the person's own. `goals_set: false` means ask for their
  goals (`PUT /settings` with `goals`) before the first session. Goals change the plans and the
  coach; after changing them, get the recommendation again. Show `full_body_class` and
  `cardio_class` wherever the app names an outside session of kind `alpha_fit` or `peloton`.
- **Plan JSON.** `plan: focus, minutes, parts[]`; `part: kind, minutes, rounds, steps[]`;
  `step: type, exercise_id, name, cue, sets, reps_low, reps_high, weight_lb, seconds,
  distance_mi, zone, target_mph, swap_options[]`. Parts with no time are left out, so a
  30-minute plan has no strength part and a plan with runs off has no finisher.
- **Item ids.** A step is addressed as `"<part index>.<step index>"`, counted from 0 in the
  plan JSON (for swaps and skip/swap events).
- **Strength part.** Steps come in groups: the main lift, then (usually) a core move to do
  during the rest, then a `rest` step. Do the group `sets` times: main set, paired set, rest.
- **Circuit, finisher.** Do the steps in order, `rounds` times. A trailing `rest` step is the
  rest between rounds.
- **Runs.** `seconds` is the countdown: `distance_mi / target_mph`. For timed intervals
  `distance_mi` is what that time covers at the target speed. Speeds start at the low end of
  the zone in Settings.
- **Weights.** `weight_lb` is the double-progression suggestion; `null` means no history yet
  or a bodyweight move. The phone logs what you actually did. PowerBlock weights are per
  dumbbell, snapped to a weight the handles make and capped at `settings.powerblock.max_lb`;
  `at_max` on a next weight means add reps, not weight.
- **Events.** `POST /sessions/{id}/events` takes batches; every event has a `client_id` and a
  repeated `client_id` is ignored, so retrying a batch is always safe.
- **Offline start.** `POST /sessions` accepts a client-made `id`; posting it again returns the
  same session.
- **Dates.** "Today" is Prometheus's local date (`TZ`, default America/New_York).
- **Profiles.** `profile` on `POST /plans` and `POST /coach/day` picks the equipment
  (default `home`). On a profile without a treadmill, run steps carry `mode: "bike"` or
  `"bodyweight"` with `zone` and `seconds` but no `target_mph` or `distance_mi`. Travel sets
  never feed home weights; bests compare within a profile. `POST /profiles/describe` only
  drafts a checklist; nothing is saved until `PUT /profiles/{id}`.
- **Coach.** `POST /coach/day` returns a normal plan; `built_by` says whether the coach's
  picks shaped it (`ai`) or the rules built it alone (`rules`), and `coach` holds the reason,
  the picks used and dropped (with the rule that dropped each) or `fallback_reason`. Every
  plan has `built_by`. Reviews (`GET /coach/reviews`, `POST /sessions/{id}/recap`) carry
  `headline` (the two-line recap), `improving`, `stalled`, `change` and `suggestions`; show
  Accept only on `status: valid`. Accept re-checks with the rules and answers `409` with the
  reason if they now say no. The session review is written in the background after
  `finish`, so call `recap` a moment later (it writes one if missing).
"""


def to_markdown(spec: dict) -> str:
    lines = ["# Forge Lab API", "",
             "Generated from the FastAPI app by `make openapi`; do not edit by hand.", "",
             f"Version {spec['info']['version']}. Machine-readable: `shared/openapi.json`.", "",
             "| Method and path | What it does |", "| --- | --- |"]
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            lines.append(f"| {method.upper()} {path} | {op.get('summary', '')} |")
    return "\n".join(lines) + "\n" + API_NOTES


def main() -> int:
    spec = app.openapi()
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
    (root / "shared").mkdir(exist_ok=True)
    (root / "docs").mkdir(exist_ok=True)
    (root / "shared" / "openapi.json").write_text(json.dumps(spec, indent=2) + "\n")
    (root / "docs" / "api.md").write_text(to_markdown(spec))
    print(f"Wrote {root / 'shared' / 'openapi.json'} and {root / 'docs' / 'api.md'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
