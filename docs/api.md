# Forge Lab API

Generated from the FastAPI app by `make openapi`; do not edit by hand.

Version 0.1.0. Machine-readable: `shared/openapi.json`.

| Method and path | What it does |
| --- | --- |
| GET /health | Liveness, database check, app version |
| GET /settings | Pace zones, max heart rate, equipment, banned and favorite moves |
| PUT /settings | Change any of the settings |
| GET /recommendation | Focus the planner suggests today and why |
| POST /plans | Build a full session plan |
| GET /plans/{plan_id} | A plan built earlier |
| POST /plans/{plan_id}/swap | Two other moves from the same slot |
| POST /sessions | Start a session from a plan; returns the session id |
| POST /sessions/{session_id}/events | Batched set logs, run segments, skips, swaps and notes |
| POST /sessions/{session_id}/finish | Heart-rate summary, effort, energy, sore spots; returns bests and next weights |
| POST /sessions/{session_id}/recap | Optional two-line recap through the Claude API (not built yet) |
| POST /outside | Log Alpha Fit or a Peloton class so the rotation counts it |
| GET /history | Recent sessions and per-move weight history |
| GET /export/workouts.csv | One row per session, the workout log's columns |

## Conventions

- **Auth.** Every endpoint except `GET /health` needs `Authorization: Bearer <device token>`.
  A missing or unknown token gets `401`. Tokens come from `python -m app.tokens create <name>`
  on Prometheus and are stored hashed.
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
