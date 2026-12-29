# Forge Lab API

Generated from the FastAPI app by `make openapi`; do not edit by hand.

Version 0.1.0. Machine-readable: `shared/openapi.json`.

| Method and path | What it does |
| --- | --- |
| GET /health | Liveness, database check, app version |
| GET /auth/providers | Whether Sign in with Apple is on |
| POST /auth/nonce | A single-use nonce for Apple, good for 10 minutes |
| POST /auth/apple | Sign in with Apple |
| POST /auth/dev | Test login, only with AUTH_DEV_LOGIN=true |
| GET /me | Who you're signed in as |
| PATCH /me | Change your name |
| GET /me/sessions | Phones you're signed in on |
| DELETE /me/sessions/{session_id} | Sign a phone out |
| POST /auth/sign-out | Sign out: this token stops working |
| GET /household | Members and open invites (owner only) |
| POST /household/invites | A one-time invite code, shown once, good for 7 days (owner only) |
| DELETE /household/invites/{invite_id} | Cancel an unused invite (owner only) |
| DELETE /household/members/{user_id} | Remove a member: signed out everywhere, data kept (owner only) |
| GET /settings | Your goals, program, speeds, max heart rate and moves, and the gym's equipment |
| PUT /settings | Change any of the settings |
| GET /profiles | Equipment profiles: Home first, then saved travel profiles |
| GET /profiles/{profile_id} | One equipment profile |
| PUT /profiles/{profile_id} | Save a profile from the checklist (create or replace); `home` is the owner's to change |
| DELETE /profiles/{profile_id} | Delete a travel profile |
| POST /profiles/describe | Describe a gym in plain words; get a draft checklist to confirm |
| GET /recommendation | Focus the planner suggests today and why |
| POST /plans | Build a full session plan |
| POST /plans/short | Build a ten-minute workout or a five-minute stretch |
| GET /plans/saved | Workouts saved by an AI app and not started yet, newest first |
| GET /plans/{plan_id} | A plan built earlier |
| POST /plans/{plan_id}/swap | Two other moves from the same slot |
| POST /sessions | Start a session from a plan; returns the session id |
| POST /sessions/{session_id}/events | Batched set logs, run segments, skips, swaps and notes |
| POST /sessions/{session_id}/finish | Heart-rate summary, effort, energy, sore spots; returns bests and next weights |
| POST /sessions/{session_id}/recap | The session's progress review; its headline is the two-line recap |
| DELETE /sessions/{session_id} | Delete a workout for good: its sets, runs, heart rate, effort and review |
| POST /outside | Log a class done elsewhere so the rotation counts it |
| GET /history | Recent sessions and per-move weight history |
| GET /export/workouts.csv | One row per session, the workout log's columns |
| POST /heart/days | Save days of numbers from Apple Health (sending a day again replaces it) |
| GET /heart/readiness | How recovered you are, and why |
| GET /heart/trends | Resting heart rate, HRV and VO2 max over time |
| GET /heart/daily | Every daily number from Apple Health over time |
| POST /activities | Save workouts from Apple Health (sending one again replaces it), and take out deleted ones |
| GET /activities | Workouts from every app, and Forge Lab's own, newest first |
| GET /coach/status | Is the AI coach on? |
| POST /coach/day | Shape today from how the day looks; the rules check and build the plan |
| GET /coach/reviews | Stored progress reviews, newest first |
| POST /coach/reviews/weekly | Write a weekly review now, for the 7 days ending on `date` (default today) |
| POST /coach/reviews/{review_id}/suggestions/{index}/accept | Accept a suggestion; the rules re-check it first (409 if they now say no) |
| POST /coach/reviews/{review_id}/suggestions/{index}/dismiss | Dismiss a suggestion |
| POST /body-weight | Log body weight (idempotent by client_id) |
| GET /body-weight | Body weight log, oldest first |
| GET /exercise-photos | Which moves have photos |
| GET /exercise-photos/{exercise_id}/{pose} | One of a move's two photos: pose 0 or 1 |

## Conventions

- **Auth.** Every endpoint except `GET /health` and signing in needs `Authorization: Bearer <token>`.
  A missing, unknown or revoked token gets `401`. Signing in gives the token, which is stored hashed.
- **Signing in.** With Apple only: get a nonce from `POST /auth/nonce`, give Apple its SHA-256 (hex), and
  send Apple's token back with the nonce to `POST /auth/apple`. Someone new gets `403` without a good
  `invite_code`; the same token can be sent again with one.
- **Whose data.** Everything is the signed-in person's own, except equipment profiles and the
  exercise catalog, which are the household's. Someone else's id is a `404`.
- **Settings and goals.** `GET /settings` is the person's own. `goals_set: false` means ask for their
  goals (`PUT /settings` with `goals`) before the first session. Goals change the plans and the
  coach; after changing them, get the recommendation again. Show `full_body_class` and
  `cardio_class` wherever the app names an outside session of kind `alpha_fit` or `peloton`.
- **Exercise photos.** `GET /exercise-photos` lists the moves that have two photos; the rest have a name and
  a cue only. Keep copies under `version`, and get them again when it changes.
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
