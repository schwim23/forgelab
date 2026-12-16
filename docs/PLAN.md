# Forge Lab: first build plan

Dec 16, 2026 · @Mike Schwimmer

The first build is an iPhone and Apple Watch app plus a small Docker stack on Prometheus that together run one full 30 to 60 minute basement session hands free: the server builds a varied session, the phone on its stand coaches it through your AirPods, and the Watch supplies heart rate, while Netflix plays on the TV untouched.

## Summary

The first build of Forge Lab, your home gym coach app, covers the design doc's phase 0 tests, all of phase 1, and the voice and Watch parts of phase 2, because AirPods voice and heart rate are the two things you called essential. Apple TV, coach chat and readiness come in the next build. Built from [Home gym coach app: design and training plan](https://claude.ai/artifact/H6ekDCDShyqiUTs6RqcxQK).

**Done means:** you pick "Upper, 30 minutes" on the phone, start it, and finish the whole session, including three treadmill runs at 7.5 mph, without touching the phone, with live heart rate on screen and the workout saved to Apple Health and to Prometheus.

The build runs as seven milestones, M0 to M6, each one usable in the gym on its own. A rough size is four to six weekends of Claude Code work, with M0 answering the three riskiest questions in the first evening.

## MVP scope

The first build does one job well: build a varied session and coach it by voice with heart rate. Everything that needs the TV, a language model or all-day health data waits.

| Area | In the first build | Later |
| --- | --- | --- |
| Session planning | Four focus areas, 30, 45 or 60 minutes, the five-part session, movement slots filled from your exercise pools, the 7-day no-repeat rule for circuit moves, 2-week hold for strength lifts, your pace zones, recovery rules, logging Alpha Fit and Peloton as outside sessions | Readiness check from resting heart rate and HRV, weekly planning around Alpha Fit |
| Progression | Double progression per move from your logged sets | Phase changes and lighter weeks on the 12-week calendar |
| iPhone | Today, Build and Workout screens, a summary card, a simple History list, works offline once the session is downloaded, Live Activity | Coach tab, charts, protein trend |
| Voice | AirPods mic, on-device speech to text, a fixed command grammar, spoken template cues with a tone, music ducking | Apple's on-device model for loose phrases, faster-whisper fallback, Piper voice |
| Apple Watch | Companion app that runs the workout, live heart rate, zone, active calories, a haptic before rest ends, workout saved to Health as Functional Strength Training | Watch-only workouts, outdoor runs |
| Treadmill | Spoken speed and distance per segment, a countdown from distance and speed, "I'm at seven eight" adjusts the timer | Pace nudges from heart rate |
| Server | FastAPI, planner, Postgres, nightly backup, reached by tailscale serve, one device token | Session hub WebSocket, pyatv, Jellyfin, faster-whisper, Piper |
| LLM | Optional two-line recap after a workout through the Claude API, off by default | Coach chat, weekly review |
| Feeds | A workout CSV export from Prometheus | Writing to the workout, food and mood log page and Open Wearables |
| Apple TV | None: Netflix plays as it does today | tvOS Coach mode, pause and resume on cue |

Two things stay manual on purpose. You set the treadmill speed by hand, since I found nothing showing the Landice console takes app control (worth a look on its manual), and the app trusts the speed you say. Weights come from the PowerBlock or the FT2 pin you pick, so the app only suggests a number and logs what you say.

## Repo layout

One private repo, `schwim23/forgelab`, holds both halves so the API contract lives in one place; you created it on Dec 16, and Claude Code fills it.

```
forgelab/
  README.md                 how to run each part, kept current
  docs/
    PLAN.md                 this plan, pasted in
    DESIGN.md               the design doc, pasted in
    api.md                  endpoint list, generated from FastAPI
  shared/
    openapi.json            exported from the server; the iOS client is generated from it
    exercises.yaml          exercise library: slots, stations, cues, increments
  server/
    pyproject.toml          uv, Python 3.12
    compose.yaml            api, db, backup
    .env.example            no secrets committed
    app/
      main.py               FastAPI app, auth middleware
      models.py             SQLAlchemy models
      schemas.py            Pydantic request and response types
      routes/               plans, sessions, sets, settings, outside, export
      planner/
        builder.py          five-part session builder
        slots.py            fills slots from pools, variety rules
        progression.py      double progression
        pace.py             pace zones and run segments
        recovery.py         48-hour and hard-day rules
      recap.py              optional Claude API recap
    migrations/             Alembic
    seed/                   loads shared/exercises.yaml
    tests/                  pytest, including 500 generated plans
    scripts/backup.sh       nightly pg_dump
  ios/
    ForgeLab.xcodeproj
    ForgeLab/               iPhone app (SwiftUI)
      Features/Today, Build, Workout, Summary, History
      Voice/                speech, grammar, cue speaker, audio session
      Health/               mirrored workout, heart rate, zones
      Data/                 API client, SwiftData cache, sync queue
      LiveActivity/
    ForgeLabWatch/          watchOS app
    ForgeLabTests/          grammar tests, plan decoding, sync
    Config/Server.xcconfig  server URL per build, token not committed
```

Python for the server matches how you work, and keeping the planner on Prometheus means you can change rules without a new iPhone build. The iPhone keeps the downloaded session, so a Prometheus restart mid-workout changes nothing.

## Prometheus server

Three containers in one Docker Compose stack, reachable only inside your tailnet at one HTTPS name, with the Claude API as the single outside call.

| Service | Image | Job |
| --- | --- | --- |
| api | Python 3.12 slim, FastAPI, Uvicorn | Plans, sessions, sets, settings, export; the planner runs inside it as a library |
| db | Postgres 17 | All data, on a named volume |
| backup | Postgres 17 with cron | Nightly pg\_dump to a folder on the host, keeping 14 days |

**Network.** The api binds to 127.0.0.1:8080 on the host only. `tailscale serve --bg --https=443 http://127.0.0.1:8080` publishes it as `https://prometheus.<your-tailnet>.ts.net` with a real certificate, so iOS needs no security exceptions. Never Funnel. The iPhone runs the Tailscale app.

**Auth.** One random device token per device, sent as a bearer header and stored in the iPhone Keychain. Tokens are hashed in the database and created with a small CLI command on Prometheus. No accounts or logins.

**Endpoints for the first build**

| Method and path | What it does |
| --- | --- |
| GET /health | Liveness, database check, app version |
| GET /settings, PUT /settings | Pace zones, max heart rate, equipment, banned and favorite moves |
| GET /recommendation | Focus the planner suggests today and why |
| POST /plans | Body: focus, minutes, run on or off, run distance, intensity, moves to skip. Returns a full session plan |
| POST /plans/{id}/swap | Body: item id. Returns two other moves from the same slot |
| POST /sessions | Starts a session from a plan; returns the session id |
| POST /sessions/{id}/events | Batched set logs, run segments, skips, swaps and notes, each with a client id so a retry never logs twice |
| POST /sessions/{id}/finish | Heart-rate summary, effort and energy taps, sore spots; returns new bests and the next weights |
| POST /outside | Logs Alpha Fit or a Peloton class so the rotation counts it |
| GET /history | Recent sessions and per-move weight history |
| GET /export/workouts.csv | One row per session, the same columns as the channel's workout log |
| POST /sessions/{id}/recap | Optional: two-line recap through the Claude API |

**Planner rules in code.** Each rule from the design doc becomes one function with its own tests: fill slots from pools, no circuit move within 7 days, strength lifts held two weeks, at most two stations plus the treadmill per circuit, the time budget in the 30, 45 and 60 minute table, the cut order when time is short, 48 hours between leg-heavy days with Alpha Fit counted, no intervals the day before Alpha Fit, sprints at most once a week, and run speeds inside your zones (walk 3.5, easy 6.0 to 7.0, moderate 7.2 to 7.6, hard 8.3 to 8.8, sprint 10 to 11 mph). Same inputs and the same date always give the same plan, so tests are repeatable.

**Claude API.** Only `recap.py` calls it, only when `RECAP_ENABLED=true`, with the key in `.env` on Prometheus and the model set by `RECAP_MODEL` (a small, cheap model such as Claude Haiku is enough for two lines). If the call fails the session still saves. Nothing about you beyond the session numbers goes in the prompt.

**Load on Prometheus.** The stack should idle well under 1 GB of RAM and near zero CPU, so it sits comfortably beside MikeCast, Readcast and the planned Open Wearables containers.

## iPhone and Watch app

A SwiftUI iPhone app that runs the session on the phone itself, plus a small watchOS app for heart rate; minimum iOS 26 and watchOS 26, since on-device SpeechAnalyzer needs iOS 26.

**Screens**

| Screen | What it does in the first build |
| --- | --- |
| Today | Recommended focus and why, this week's dots, a Start button, "Log Alpha Fit" and "Log Peloton class" |
| Build | Time chips (30, 45, 60), four focus cards with the Recommended badge, runs on or off, run distance per round, intensity, skip a move, then a preview of all five parts with weights, reps and run speeds |
| Workout | One move at a time in large type for the phone on its stand: part and time left, move, set 2 of 3, target reps and weight, next move, a rest or run ring, and a bottom strip with heart rate, zone color and calories. Buttons for Done, steppers, Swap, Skip, Pause |
| Summary | Time, sets, total weight, run distance, minutes per heart-rate zone, calories, new bests, then effort 1 to 10, energy 1 to 5 and sore spots |
| History | A list of past sessions and each move's last weights |

**Session engine.** The downloaded plan runs as a state machine on the phone: warm-up, strength block, circuit, finisher, cool-down, each made of timed or counted steps. Events (set logged, run done, skip, swap, note) go into a local SwiftData queue and sync to Prometheus whenever it answers, so Wi-Fi or server trouble never stops a workout. The screen stays awake during a session.

**Treadmill segments.** Each run step carries distance, zone and target speed, and the countdown is distance divided by speed: 0.5 mi at 7.5 mph is 4:00, 0.25 mi at 7.4 mph is 2:02. The coach says "Run: half a mile at seven point five" and calls the last 30 and 10 seconds. If you say "I'm at seven eight", it logs 7.8 mph and recomputes the time left; if the speed you say is outside the zone it logs it anyway and says so once.

**Voice through AirPods**

1. Audio session: play and record with Bluetooth so the AirPods Pro mic is the input, and other audio ducks under the coach. Netflix on the TV goes through the soundbar and isn't touched; transparency mode lets you hear both.
2. Listening: SpeechAnalyzer with a SpeechTranscriber runs only while a workout is active, on device, with partial results.
3. Grammar: a small Swift parser turns text into a typed command; anything it can't parse gets "Didn't catch that" and nothing changes.
4. Speaking: AVSpeechSynthesizer reads template cues, with a short tone before each so you know it's the coach.
5. Background: the app keeps listening with the phone locked; M0 proves this holds for 60 minutes.

| You say | Command |
| --- | --- |
| "Done", "Ten at fifty", "Eight, felt easy" | Log set with reps, weight, effort |
| "Next", "Skip", "Swap this", "First one" or "Second one" | Move on, skip, ask for two swaps and pick |
| "Rest", "Thirty more seconds", "Pause", "Resume" | Timers |
| "Start the run", "I'm at seven eight" | Start the run countdown, record the actual speed |
| "How am I doing?", "What's next?", "How many left?" | Spoken status |
| "Make today shorter" | Re-plan the rest on the phone using the cut order |
| "Note: shoulder feels tight" | Save a note to the session |
| "End workout" | Finish and open the summary |

Numbers come in many spoken forms ("fifty", "5 0", "fifty five", "seven point eight", "seven eight"), so the grammar gets a large unit-test table recorded from your own voice in M3.

**Apple Watch.** Starting a session on the phone opens the Watch app, which starts a Functional Strength Training workout session and mirrors it to the iPhone, so heart rate, calories and elapsed time reach the phone every few seconds. The Watch shows heart rate, zone and a timer, taps your wrist 5 seconds before rest ends, and saves the single workout to Apple Health so your rings stay right. Zones come from Apple's heart-rate zones where your iOS version provides them, otherwise from the max heart rate you enter in Settings.

**Live Activity.** The Lock Screen shows the current move, the countdown and heart rate, so a locked phone still works as the coach screen.

## Data model

Ten Postgres tables cover the first build; the exercise library is seeded from `shared/exercises.yaml` so you can edit moves in a text file.

| Table | Key columns | Notes |
| --- | --- | --- |
| exercises | id, name, slot, station, equipment, unilateral, rep\_range, load\_increment\_lb, cues, active | Slot is horizontal push, vertical pull, row, vertical push, accessory, squat, hinge, single leg, glute, core, carry, warm-up, stretch. Station is treadmill, FT2, Smith, PowerBlock, bench, floor |
| exercise\_prefs | exercise\_id, state | favorite or banned |
| settings | pace zones (mph), max\_hr, rest\_weekday, units | One row |
| plans | id, created\_at, focus, minutes, options, plan\_json, seed | The full generated session; the seed makes it repeatable |
| sessions | id, plan\_id, started\_at, ended\_at, status, effort\_rpe, energy, sore, notes | One per workout |
| set\_logs | id, session\_id, client\_id, exercise\_id, set\_no, reps, weight\_lb, rir, logged\_at | client\_id is unique so retries can't double-log |
| run\_segments | id, session\_id, client\_id, zone, distance\_mi, target\_mph, actual\_mph, seconds | Actual speed is what you said |
| hr\_summaries | session\_id, avg\_hr, max\_hr, kcal\_active, zone\_seconds (5 values) | Sent by the phone at finish |
| outside\_sessions | id, date, kind, minutes, notes | Alpha Fit (counts as full body and leg-heavy) or Peloton class |
| device\_tokens | id, name, token\_hash, created\_at, revoked\_at | One per device |

The plan itself is JSON shaped like this, and the iPhone decodes exactly this shape from the OpenAPI file:

```
plan: focus, minutes, parts[]
  part: kind (warmup | strength | circuit | finisher | cooldown), minutes, rounds, steps[]
    step: type (lift | run | hold | rest | stretch), exercise_id, name, cue,
          sets, reps_low, reps_high, weight_lb, seconds,
          distance_mi, zone, target_mph, swap_options[]
```

On the phone, SwiftData keeps the current plan, the event queue and the last 30 days of weights so Build can preview offline.

## Milestones and acceptance tests

Seven milestones, in order; M1 on Prometheus and M0 on the Mac can run side by side, and each one ends with a test you can do yourself in the basement or at the terminal.

| Milestone | Where | What gets built | Done when |
| --- | --- | --- | --- |
| M0. Three spike tests | Mac, your phone and Watch | Throwaway test app: (1) Watch workout mirrored to the iPhone, (2) SpeechAnalyzer through AirPods Pro with the treadmill running, (3) listening and speaking with the phone locked for 60 minutes | Heart rate reaches the phone at least every 5 seconds for 20 minutes; 20 spoken commands at 7.5 mph give 18 or more right; the locked phone still hears "Next" after 60 minutes. Any miss changes the plan before M2 |
| M1. Server and planner | Prometheus | Repo, Compose stack, tailscale serve, tokens, exercise library for your gym, planner with every rule, all first-build endpoints, OpenAPI export, nightly backup | `pytest` passes, including 500 generated plans checked against every rule; from your phone on cellular with Tailscale on, `/health` answers and a 30-minute Upper plan comes back in under a second; an unknown token gets a 401 |
| M2. Phone coach with buttons | Mac | iPhone app: Today, Build, Workout, Summary, History, the session engine, offline queue and sync | You finish a 30-minute Upper session using only taps; turning Wi-Fi off mid-session loses nothing, and the sets appear on Prometheus once it's back |
| M3. Voice | Mac | Audio session, SpeechAnalyzer, grammar, spoken cues, ducking, Live Activity | You finish a 45-minute Lower session without touching the phone; the grammar's test table (at least 150 phrases, many recorded from your voice) passes; no more than two "Didn't catch that" in the session |
| M4. Watch and heart rate | Mac | watchOS app, mirrored workout, zones, calories, the rest haptic, Health save | The workout shows in the Fitness app as Functional Strength Training with the right length and calories; minutes per zone on the summary match the Fitness app within a minute |
| M5. Progression and history | Both | Double progression, the 7-day and 2-week variety rules working on real history, History screen, CSV export, Alpha Fit and Peloton logging | Your second Upper session uses different circuit moves and suggests heavier weights where you hit the top of the range; logging Alpha Fit on a Friday moves Saturday's recommendation off Lower |
| M6. TestFlight | Mac | Kettle Ember icons, privacy strings, a build to internal TestFlight; optional Claude API recap | The app installs on your phone and Watch from TestFlight and runs a full session; with the recap turned on, a two-line recap appears on the summary |

If M0's speech test fails in the treadmill noise, the fallback is a spoken "Coach" prefix, then push-to-talk on the Watch, before trying faster-whisper on Prometheus. If heart-rate mirroring is flaky, the Watch app sends its own updates to the phone over WatchConnectivity instead.

## TestFlight path

During M0 to M5 you run straight from Xcode onto your phone and Watch; at M6 the app goes to internal TestFlight the same way the Shadowlawn Cup app did, with no App Store review and no public listing.

1. **IDs and signing.** Xcode automatic signing with your developer team creates the iPhone and Watch app IDs. Pick a bundle ID you'll keep, such as one under a domain you own; turn on the HealthKit capability for both, and Background Modes (audio) for the iPhone.
2. **Privacy strings.** Health read and write, microphone, and speech recognition, each in one plain sentence. Without them the app crashes the first time it asks.
3. **Server address per build.** Keep the tailnet URL in `Config/Server.xcconfig`, as the Shadowlawn Cup app does, so every build knows where its server is. The device token is entered once on the phone and lives in the Keychain, never in the repo.
4. **App Store Connect record.** Create the app with a name nobody else has taken; it stays unreleased forever.
5. **Upload.** Archive and upload from Xcode, or from the terminal with the App Store Connect API key you already use for the Shadowlawn Cup app.
6. **Internal testers only.** Add yourself to an internal group. Internal builds need no Beta App Review, and only people you add can install it.
7. **Expiry.** TestFlight builds expire after 90 days, so plan a fresh build each quarter; the server doesn't change when you do.

Tailscale must be running on the iPhone for the app to reach Prometheus. The app checks `/health` on launch and says plainly when it can't, and an already downloaded session still runs.

## Claude Code prompts

Five prompts, in milestone order; before the first, clone the repo on Prometheus and your Mac (`gh repo clone schwim23/forgelab`) and export this doc and the design doc to Markdown as `docs/PLAN.md` and `docs/DESIGN.md`, since Claude Code on your machines can't open these docs.

**1. Prometheus, M1: server and planner**

```
You're building the server half of my home gym coach app in ~/forgelab (private repo schwim23/forgelab).
Read docs/PLAN.md and docs/DESIGN.md first; PLAN.md wins where they differ. Do milestone M1 only.

Build in server/: Python 3.12 with uv, FastAPI, SQLAlchemy 2, Alembic, Pydantic v2, Postgres 17, pytest.
- compose.yaml with api, db (named volume) and backup (nightly pg_dump to ./backups, keep 14 days).
  api binds to 127.0.0.1:8080 only. Secrets in .env (commit .env.example only).
- Auth: bearer device tokens, stored hashed; a CLI `python -m app.tokens create <name>` prints a new one once.
- Tables and plan JSON exactly as PLAN.md "Data model". Seed exercises from shared/exercises.yaml;
  write that file from the DESIGN.md exercise pools, with slot, station, rep range, load increment
  (5 lb lower body, 2.5 to 5 lb upper body) and two or three short spoken cues per move.
- Planner in app/planner as pure functions with no database access, so it's easy to test:
  five-part session sized by the 30/45/60 table; fill slots from pools; no circuit move repeats within 7 days
  unless its pool runs out; strength lifts hold 2 weeks then rotate in the slot; at most two stations plus the
  treadmill per circuit; cut order finisher, then circuit rounds, then strength sets; 48 h between leg-heavy
  days (Alpha Fit counts as full body and leg-heavy); no intervals the day before Alpha Fit; sprints at most
  once a week; run speeds only inside my zones: walk 3.5, easy 6.0-7.0, moderate 7.2-7.6, hard 8.3-8.8,
  sprint 10-11 mph, starting at the low end; double progression per move. A seed makes a plan repeatable.
- All endpoints in PLAN.md "Endpoints for the first build" except /recap (leave a stub returning 501).
- Export OpenAPI to shared/openapi.json with a make target.
- Tests: unit tests per rule, plus a property test that generates 500 plans over a fake 8-week history and
  checks every rule and that each plan's minutes land within 2 of the target.
- README: how to start the stack, create a token, and run `tailscale serve --bg --https=443 http://127.0.0.1:8080`.
  Don't run tailscale serve yourself; I'll do it.
Commit as you go. Ask me before pushing to GitHub, before installing anything system-wide, and before
opening any port beyond 127.0.0.1. Tell me what to test from my phone when you're done.
```

**2. Mac, M0: three spike tests**

```
In ~/code/forgelab/ios/Spikes, make a throwaway Xcode project (iOS 26, watchOS 26 companion) to test three
things for my home gym coach app before the real build. Read docs/PLAN.md, section "Milestones", M0.
1. Watch starts an HKWorkoutSession (functionalStrengthTraining) with HKLiveWorkoutBuilder and mirrors it to the
   iPhone with startMirroringToCompanionDevice; the iPhone shows heart rate and active calories with timestamps
   and logs the gap between updates.
2. SpeechAnalyzer + SpeechTranscriber on device, audio session playAndRecord with Bluetooth so my AirPods Pro
   are the mic. Show partial and final text big on screen and log each final phrase with a timestamp to a file
   I can share, so I can score 20 commands said while running at 7.5 mph.
3. Same listening plus AVSpeechSynthesizer speaking "Next is ready" every 5 minutes with the phone locked,
   for 60 minutes. Log whether each phrase was heard and each cue spoken.
Keep it minimal; this code gets thrown away. Use automatic signing with my team. Give me a short checklist of
how to run each test and what to send back.
```

**3. Mac, M2: the phone coach with buttons**

```
Build the real iPhone app in ~/code/forgelab/ios (SwiftUI, iOS 26, SwiftData). Read docs/PLAN.md and
docs/DESIGN.md; do milestone M2 only. Generate the API client from shared/openapi.json
(swift-openapi-generator). Server URL comes from Config/Server.xcconfig; the device token is typed once in
Settings and kept in the Keychain.
Screens: Today, Build, Workout, Summary, History as PLAN.md "Screens" describes. Workout is read from the floor
on a phone stand: very large type, high contrast, screen kept awake.
Session engine: the downloaded plan runs as a state machine on the phone; every event goes to a SwiftData queue
with a client id and syncs to POST /sessions/{id}/events when the server answers. Treadmill steps count down
distance / speed (0.5 mi at 7.5 mph = 4:00).
No voice and no Watch yet, but put the command handling behind one protocol so voice can drive the same
actions in M3. Unit-test the engine and the sync queue. Commit as you go and ask before pushing.
```

**4. Mac, M3 and M4: voice and Watch**

```
Continue in ~/code/forgelab/ios. Read docs/PLAN.md and the results of the M0 spikes in docs/M0-results.md.
M3: audio session as M0 proved, SpeechAnalyzer listening only during a workout, a Swift grammar for every
command in PLAN.md's voice table (numbers in many spoken forms), spoken template cues with a short tone,
ducking, and a Live Activity. Unit-test the grammar with at least 150 phrases from tests/phrases.csv,
which I'll extend with my own recordings. Unknown phrases say "Didn't catch that" and change nothing.
M4: watchOS app as PLAN.md "Apple Watch": mirrored workout, heart rate, zone, calories, a haptic 5 s
before rest ends, one workout saved to Health. Zones from HealthKit where available, else from max HR in
Settings. Send the heart-rate summary at finish. Do M3 fully before M4, and stop after each so I can test
in the gym.
```

**5. Prometheus then Mac, M5 and M6**

```
Server (Prometheus): finish M5 in server/. Progression and the 7-day and 2-week variety rules now read real
history; POST /outside logs Alpha Fit and Peloton; GET /export/workouts.csv writes one row per session with
date, type, focus, minutes, run miles, avg HR, calories, effort, energy, notes. Optional recap: recap.py
calls the Claude API only when RECAP_ENABLED=true, key and RECAP_MODEL from .env, sends only session numbers,
and a failed call never blocks saving. Tests for each.

App (Mac): History screen, Alpha Fit and Peloton buttons, recap on the summary when present. Then M6: icons,
privacy strings, archive, and a TestFlight upload to internal testers with my App Store Connect API key.
Ask me before uploading.
```

## What connects later

The first build leaves clean hooks for three things you already have or planned, without depending on any of them.

- **Workout, food and mood log page.** The CSV export uses the same columns as the workout log, so a later step can post each finished session there, or the page can read the export. Protein and food stay on that page; the History tab can show the protein trend once the page shares it.
- **Open Wearables on Prometheus.** When that stack is running, the readiness check (resting heart rate and overnight HRV against your two-week average) reads its data instead of asking HealthKit again. Both run on the same box, so it's a local database read.
- **Apple TV and the coach.** The next build adds the session hub WebSocket, the tvOS Coach mode for sessions without a show, pyatv pause and resume of Netflix for longer cues, and the Coach chat tab and weekly review through the Claude API. The plan JSON and the event stream are already shaped for them.

## Decisions and open items

I made these calls so the build can start now; each is easy to change before its milestone.

| Decision | Why | Change by |
| --- | --- | --- |
| Voice and Watch heart rate are in the first build | You called AirPods voice critical and asked for pulse and calories | Before M3 |
| Native SwiftUI, iOS 26 and watchOS 26 minimum | On-device speech, HealthKit mirroring and Live Activities need native code | Before M2 |
| Postgres, not SQLite | Concurrent writes from phone, export and later services; same tooling as your other stacks | Before M1 |
| Planner on Prometheus, session runs on the phone | Rules change without an app build; a workout never depends on the network | Before M1 |
| Claude API only for an optional recap | Nothing in the first build needs a model; chat comes with the coach build | Any time |
| Treadmill speed and weights entered by voice, not read from equipment | No equipment link confirmed | Any time |
| One repo, `schwim23/forgelab` | Shared API contract and exercise library | Before M1 |

**Open items for you**

- [ ] Look in the Landice manual or console menu for Bluetooth or an app connection; if it has one, auto-reading belt speed becomes a later feature.
- [ ] Pick a bundle ID by M6. The app name is settled: Forge Lab, with the Kettle Ember icon (a kettlebell with a flame inside). The final iPhone, Watch and Apple TV icon files are in forge-lab/logo/final in the fitness channel's files.
- [ ] Note your max heart rate if Apple's heart-rate zones don't show in the Health app on your phone; the app needs one or the other for zones.
