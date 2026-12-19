# Forge Lab

Home gym coach: an iPhone and Apple Watch app (in `ios/`, from M2) plus a small Docker
stack on Prometheus that plans varied 30, 45 or 60 minute sessions and keeps the log.
The plan is [docs/PLAN.md](docs/PLAN.md); the design is [docs/DESIGN.md](docs/DESIGN.md);
the API is [docs/api.md](docs/api.md).

```
docs/      PLAN.md, DESIGN.md, api.md (generated)
shared/    exercises.yaml (the exercise library), openapi.json (generated)
server/    FastAPI api, planner, Postgres 17, nightly backup (Docker Compose)
ios/       iPhone app (M2: buttons), the M0 spike app in ios/Spikes
assets/    logo/: the Kettle Ember logo, app icon sources and colours
```

## Server (Prometheus)

Everything runs in Docker; nothing is installed on the host. Commands run from `server/`.

### Start the stack

```sh
cd ~/forgelab/server
cp .env.example .env               # first time only
sed -i "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(openssl rand -hex 24)/" .env
make up                            # docker compose up -d --build
curl http://127.0.0.1:8081/health  # {"status":"ok","db":"ok","version":"0.1.0"}
```

Three containers: `api` (FastAPI and the planner), `db` (Postgres 17, named volume
`forgelab_pgdata`, no published port) and `backup`. On every start the api runs the Alembic
migrations and loads `shared/exercises.yaml`, so editing a move is: edit the file,
`make up`. `make logs` follows the api log; `make down` stops everything (data stays).

The api binds to **127.0.0.1:8081** only. The plan says 8080, but Readcast already listens on
127.0.0.1:8080 on Prometheus; change `API_PORT` in `.env` if you want another port.

### Create a device token

```sh
make token NAME=iphone     # prints the token once; paste it on the sign-in screen, under Use a device token
make tokens                # list names
docker compose exec api python -m app.tokens revoke iphone
```

Tokens are random, sent as `Authorization: Bearer <token>`, and stored only as a SHA-256
hash. A token made here signs in as the owner; everyone else signs in from the app (below).
Every endpoint except `GET /health` and signing in needs a token; an unknown one gets a 401.

### The household

Each person has their own workouts, weights, settings, reviews and coaching. Equipment profiles
and the exercise catalog are shared. The owner (Mike, made by migration 0005, which gave him every
row that was there) invites the others:

1. In the app, Settings > Household > make an invite. The code is shown once, works once, and lasts
   7 days.
2. They install the app, and Tailscale signed in to a tailnet that reaches Prometheus (Tailscale's
   admin console can invite a user, or share just this machine).
3. They sign in with Apple and type the invite code, then pick their goals. Next time they need neither.

Removing someone in Settings > Household signs them out everywhere and keeps their data; a new
invite brings them back to it.

| Way in | On when | How it's checked |
| --- | --- | --- |
| Apple | `APPLE_BUNDLE_ID` is set (default) | Apple's signature, this app's bundle id, a single-use nonce |
| Phone | `SMS_SENDER=fake`; off by default | 6-digit code: 10 minutes, 5 tries; for a number, 5 codes an hour and 15 wrong tries a day |
| Google | `GOOGLE_CLIENT_ID` is set | Google's signature, this client id, a single-use nonce |
| Test login | `AUTH_DEV_LOGIN=true` | Nothing. Only for tests on your own computer |

There's no text service (they cost money), so with `fake` the code goes to the api's log instead of
a phone: the owner runs `make logs` and reads it out.

The owner's own phone keeps working on its device token after the update. To sign in with Apple
instead, add it in Settings while signed in: it joins the same account, with all its history.

**What's personal.** Goals (strength, endurance, calorie burn, any mix), training program, session
lengths, rest day, treadmill speeds and incline, max heart rate, body weight, favorite and banned
moves, what classes are called and which equipment profile to start from are each person's settings
(`GET` and `PUT /settings`). Migration 0008 gave the owner the values that used to be in the code;
everyone else starts from the general defaults. Goals set how a session's minutes are shared out, the
rests, the runs and the finisher (`server/app/planner/person.py`), and go to the coach with that
person's own history and program. Recovery, variety, equipment and progression rules are the same for
everyone. The program's dates and notes inform the coach only; no rule reads them.
`tests/api/test_personal_settings.py` fails if the owner's numbers turn up in the code again.

If a phone or token is lost: Settings lists your phones and the ways you sign in. Removing a way to sign
in also signs your other phones out. `python -m app.tokens revoke <name>` stops a device token.

**Keeping data apart.** `app/db.py` limits every ORM query on a personal table to the signed-in
person, and raises an error if code touches one without saying whose. A new personal table only
has to be `UserOwned`. `tests/api/test_isolation.py` lists every route and how it's checked, and
fails if one is missing. It can't see inside raw SQL, so don't use `text()` on those tables.

### Reach it from the iPhone

The phone reaches the api over the tailnet with `tailscale serve`, which gives a real HTTPS
certificate. Never Funnel. The plan's command was:

```sh
tailscale serve --bg --https=443 http://127.0.0.1:8080
```

On Prometheus use this instead:

```sh
tailscale serve --bg --https=8443 http://127.0.0.1:8081
```

- `8081` is where this stack listens (8080 is Readcast).
- `--https=8443` because HTTPS port 443 on this machine's tailnet name most likely
  already serves Readcast (`https://prometheus.<tailnet>.ts.net`); serving Forge Lab on 443
  would replace it. Check first with `tailscale serve status`. If 443 is free, the plan's
  port is fine.

The app's server URL (in `ios/Config/Server.xcconfig`) is then
`https://prometheus.<tailnet>.ts.net:8443`. The iPhone needs the Tailscale app on.

### Tests

```sh
make test        # everything: planner tests plus API tests on a throwaway forgelab_test database
make test-unit   # planner only, no database
```

`tests/api/test_migration.py` runs migration 0005 on a database like the one from before users and
checks that every table has the rows it had.

The planner suite includes a property test: 500 plans over a fake 8-week history, each
checked against every rule (time budget, 7-day and 2-week variety, station limit, cut order,
48 hours between leg-heavy days, no intervals before a full-body class, sprints weekly, speeds inside
the pace zones, double progression, repeatability).

### API description

```sh
make openapi     # writes shared/openapi.json and docs/api.md from the running code
```

The iPhone client is generated from `shared/openapi.json`. Interactive docs are switched off
on the server; read `docs/api.md`.

### Backups

The `backup` container runs `pg_dump` every night at 03:15 (`BACKUP_AT`) into
`server/backups/` and keeps 14 days (`BACKUP_KEEP_DAYS`). `make backup-now` takes one
immediately. To restore a dump into the running database:

```sh
docker compose exec -T db pg_restore -U forgelab -d forgelab --clean --if-exists < backups/forgelab_YYYY-MM-DD_HHMM.dump
```

That works for a dump taken at the same version. A dump from before an update leaves the newer tables
behind, and the next start fails on them, so empty the database first (this deletes what's in it now):

```sh
make backup-now && docker compose stop api
docker compose exec -T db psql -U forgelab forgelab -c "drop schema public cascade; create schema public"
docker compose exec -T db pg_restore -U forgelab -d forgelab < backups/forgelab_YYYY-MM-DD_HHMM.dump
make up                            # migrates it forward again; to stay on the old version, check that out first
```

**Updating to the household version (migrations 0005 to 0008):** update the server before the phones (the
new app needs its settings; the old app works with the new server), run `make backup-now` first, and not
around 03:15, when the nightly dump holds the tables. To go back while there's still one user, run
`docker compose run --rm api alembic downgrade 0004` with the new version, then check the old one out.
Once someone has joined, `downgrade` refuses (it would mix their data): restore the dump as above.

Safer: restore into a scratch database first and compare row counts before touching
the live one (`createdb -U forgelab forgelab_restore_test`, restore with
`-d forgelab_restore_test --no-owner`, then `dropdb` it when done).

#### Off-site copies (S3, encrypted)

The `offsite` container (rclone) copies the dumps to an S3 bucket every day at 03:45
(`OFFSITE_AT`), after the 03:15 dump. Files go through an rclone **crypt** remote, so
S3 only ever holds encrypted names and contents, under `forgelab/` in the bucket.
Copies older than 60 days (`OFFSITE_KEEP_DAYS`) are deleted. Only `forgelab_*.dump`
files are sent; `.env` is never mounted into the container.

The rclone config (the bucket's access key and the obscured encryption passwords) lives
in `server/rclone/rclone.conf`, which is gitignored and readable only by its owner.
Until it exists, the container just logs "not configured" each night.

One-time setup:

1. **Bucket** (AWS console, S3, Create bucket): a unique name such as
   `forgelab-backups-<something>`, region `us-east-1`, Block *all* public access on
   (the default), Bucket Versioning **Enable**. Then Management, Create lifecycle rule,
   name `expire-old-versions`, apply to all objects, actions "Permanently delete
   noncurrent versions of objects" (30 days) and "Delete expired object delete markers". Versioning means a stolen key can't
   destroy the backups; the rule cleans up after the nightly prune.
2. **User** (IAM, Users, Create user): name `forgelab-backup`, no console access, no
   groups. Then Add permissions, Create inline policy, JSON, with your bucket name:

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       { "Effect": "Allow", "Action": "s3:ListBucket",
         "Resource": "arn:aws:s3:::BUCKET" },
       { "Effect": "Allow",
         "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject",
                    "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"],
         "Resource": "arn:aws:s3:::BUCKET/*" }
     ]
   }
   ```

   Name it `forgelab-backup-bucket`. Then Security credentials, Create access key,
   "Application running outside AWS". Keep the tab open for the next step.
3. In `server/`: `make offsite-setup`. It asks for the bucket name, region, access key
   ID and secret (hidden), then two encryption passwords (hidden, each typed twice).
   **Save both encryption passwords in a password manager.** Without them the copies
   can never be decrypted. It finishes by checking that the key can list the bucket.
   If `rclone.conf` already holds the `forgelab-s3` remote (as on Prometheus, where it
   was written straight from `aws iam create-access-key`), it asks only for the two
   passwords. To start over: `make offsite-setup FORCE=1`.
4. `make offsite-now` sends the current dumps; it should end with "N dumps off-site".

To restore from S3, in `server/`:

```sh
make offsite-list                       # what's there, with decrypted names
mkdir -p restore
docker compose run --rm --entrypoint rclone -v "$PWD/restore:/restore" offsite \
  copy forgelab-crypt:forgelab_YYYY-MM-DD_HHMM.dump /restore/
```

then `pg_restore` the file from `restore/` as above. If this machine is gone, install
rclone anywhere, run `scripts/offsite-setup.sh` (or `rclone config`) with an access key
for the bucket and the same two encryption passwords, and run the same `copy`.

### Configuration (`server/.env`)

| Variable | Default | What it does |
| --- | --- | --- |
| `POSTGRES_PASSWORD` | none | Database password; required |
| `API_PORT` | 8081 | Host port on 127.0.0.1 |
| `TZ` | America/New_York | "Today" for plans and recommendations |
| `BACKUP_AT`, `BACKUP_KEEP_DAYS` | 03:15, 14 | Nightly dump time and retention |
| `OFFSITE_AT`, `OFFSITE_KEEP_DAYS` | 03:45, 60 | Daily encrypted copy to S3 and how long it is kept there |
| `APPLE_BUNDLE_ID`, `GOOGLE_CLIENT_ID`, `SMS_SENDER`, `AUTH_DEV_LOGIN` | the app's id, none, off, false | Ways to sign in; see "The household" |
| `RECAP_ENABLED`, `RECAP_MODEL`, `ANTHROPIC_API_KEY` | off | Optional Claude API recap, built in M6; `POST /sessions/{id}/recap` is a 501 stub until then |

Only `.env.example` is committed; `.env`, `backups/`, `rclone/` and `restore/` are ignored by git.

### AI coach (optional)

Off by default. To turn it on, set in `server/.env`:

```
COACH_ENABLED=true
COACH_MODEL=claude-opus-5-5   # any Claude model id; e.g. claude-haiku-5-5 for a cheaper coach
ANTHROPIC_API_KEY=...
```

then `make up`. `GET /coach/status` says whether it's on and why not. With it off, or when a
call fails, `POST /coach/day` and the reviews use the plain rules; each plan's `built_by`
and the API log say which path built it. See "The AI coach on the server" in
docs/DESIGN.md for what the coach may change and what the rules keep.

### Travel mode

`GET /profiles` lists Home (built in) and saved travel profiles. Save one with
`PUT /profiles/{id}` (a checklist: dumbbell range, cable, Smith, treadmill, bike, bench, bands),
or get a draft from a description with `POST /profiles/describe`. Then pass `"profile": "<id>"`
to `POST /plans` or `POST /coach/day`. Travel sessions count for recovery and variety but not
for home weight progression. Details in docs/DESIGN.md, "Travel mode".

### How the planner decides

All rules are pure functions in `server/app/planner/` with no database access:

- `builder.py`: the five parts sized by the 30/45/60 table, time estimated from the steps,
  fitted to within a minute or two; cut order finisher, circuit rounds, strength sets.
- `slots.py`: fills each movement slot from its pool; circuit moves don't repeat within
  7 days unless the pool runs out; strength lifts hold 2 weeks then rotate and are always
  compound moves; within one session moves avoid repeating a movement pattern (same
  muscles, different move); at most two stations plus the treadmill per circuit (the
  Smith bar counts as the FT2); favorites come up more, banned never. Upper and full-body
  days always include a row.
- `recovery.py`: 48 hours between leg-heavy days (a full-body class counts), no intervals the day
  before one (log the class ahead with `POST /outside`), sprints at most weekly, and
  today's recommendation.
- `pace.py`: run speeds start at the low end of your zones; countdown = distance / speed.
- `progression.py`: double progression per move. PowerBlock suggestions snap to weights
  the handles can make and stop at the dumbbell max; at the max the target is more reps.

### Home equipment and the PowerBlock config

`shared/exercises.yaml` tags every move with its equipment (`PowerBlock`, `FT2 cable`,
`FT2 Smith bar`, `FT2 lat bar`, `flat bench`, `adjustable bench`, `treadmill`) and a
movement `pattern`. The Peloton is only logged as an outside class, never planned.

```yaml
powerblock:
  max_lb: 70          # per dumbbell; raise it if the 70-90 kit is added
  steps_lb: [5, 7.5, ..., 50, 55, 57.5, 60, 65, 67.5, 70]
```

The step list comes from PowerBlock's EXP listings; delete any weight your handles won't
dial. FT2 cable-stack and Smith plate weights are not snapped. Restart the API (`make up`)
after editing the yaml.

The same options, history, date and seed always give the same plan.

## iPhone app (`ios/`)

SwiftUI, iOS 26, SwiftData, built on the Mac with Xcode. M2 so far: Today, Build, Coach, Workout,
Summary and History, run with buttons. Voice (M3) and the Watch (M4) come next.

- **Travel mode:** Build's Where picks Home or a travel profile (from `GET /profiles`), warns when the
  profile has no move for a slot, and sends it with the plan. New profile: describe the gym in a
  sentence (`POST /profiles/describe`), check the checklist, save (`PUT /profiles/{id}`); edit or delete
  in Settings. Bike and bodyweight intervals run as a timer and an effort and log as runs with distance 0.
  A session on a travel profile says so on the summary and in History (the phone remembers which
  sessions it started on one; `GET /history` doesn't say).
- **Coach tab:** Shape my day (time, focus or any, energy, sore spots, a note; `POST /coach/day`) puts
  the plan in Build's preview with the coach's reason, or why the rules built it alone. Below it, the
  progress reviews, with Accept or Dismiss on each valid suggestion and This week for a weekly review.
`ios/Spikes/` is the separate, throwaway M0 test app; its README says how to run the three tests.

### Run it on your phone

```sh
cd ios
xcodegen                     # only after editing project.yml; the project is committed
open ForgeLab.xcodeproj      # scheme ForgeLab, your iPhone, Run
```

- **Signing:** automatic, with your team from `ios/Team.xcconfig` (git-ignored):
  `DEVELOPMENT_TEAM = <your team ID>`.
  The app id needs the Sign in with Apple capability; Xcode adds it on the first signed build, or turn it
  on under Identifiers at developer.apple.com. A free personal team can't have it.
- **Server:** `ios/Config/Server.xcconfig` sets `FORGE_SERVER`, the tailnet address. Every build
  carries it; the phone needs the Tailscale app on.
- **Signing in:** the first screen offers Sign in with Apple, with an invite code the first time. The
  owner can open **Use a device token** and paste the one from `make token NAME=iphone`. An app updated
  from before sign-in stays signed in. The session is kept in the phone's Keychain, never in the repo.
  Settings > **Check the connection** says who you're signed in as.

### Voice (M3)

- With the workout running, the coach listens through the AirPods (on-device SpeechAnalyzer, nothing
  sent anywhere) and says each move, rest and run with a short tone first; your music dips only while
  it talks. The mic button on the Workout screen turns it off (remembered); it keeps going with the
  phone locked.
- `ForgeLab/Engine/VoiceGrammar.swift` turns what you say into a command: "ten at fifty", "eight, felt
  easy", "I'm at seven eight", "swap this", "first one", "thirty more seconds", "how am I doing?",
  "make today shorter", "note: shoulder feels tight", "end workout". Anything else gets "Didn't catch that"
  and changes nothing. The Workout screen shows what it heard.
- `ios/ForgeLabTests/Fixtures/phrases.csv` is the grammar's test table (phrase, command). Add your own
  recordings there: what the screen showed it heard, and the command you meant.
- **Without AirPods** it uses the phone's own mic and speaker, and the Workout screen says which mic
  it's on. That mic also hears the TV and the treadmill, so by default a command needs "Coach" first
  ("Coach, ten at fifty", or "Coach", then the command within 8 seconds). Settings > Voice > Without
  AirPods can instead show a **Hold to talk** button, or listen to everything. Either way the mic is
  shut while the coach talks and for a moment after, so it doesn't hear itself, and listening
  restarts on the new mic when AirPods connect or disconnect mid-workout
  (`ForgeLab/Engine/VoiceGate.swift`). The buttons always work too.
- **Acting without waiting:** Apple's on-device transcriber finalizes a line only after a long
  pause, which a treadmill or a TV can keep from coming. So a line that has stopped changing for about
  a second is acted on straight away (`ForgeLab/Engine/Utterances.swift`), and the same words are
  never acted on twice. A line passed over for having no "Coach" in front shows under the top bar.
- **When voice does nothing:** the line under the top bar shows which mic it's on, five bars for how
  loud the mic hears you, the words as they're heard, and in orange whatever is stopping it (no
  microphone access, the speech model still downloading, the mic in use elsewhere). With the phone
  on a cable, `log stream --predicate 'subsystem == "com.schwim23.forgelab"'` on the Mac shows each step.
- The Lock Screen and Dynamic Island show the move, its side and the countdown (a Live Activity). Tap
  it to open the Workout screen.

### TV: AirPlay and Google Cast

The workout goes on the TV as its own big-screen layout (part, move, set and target, countdown,
what's next, heart rate), not a copy of the phone; the phone stays the controller, and voice and the
Live Activity carry on. `ForgeLab/Data/TV.swift` has both.

- **Apple TV (AirPlay):** nothing to set up. During a workout open Control Center, tap Screen
  Mirroring and pick the Apple TV (the Workout screen's ⋯ menu says the same). iOS gives the app the
  TV as a second screen and it draws the big layout there.
- **Chromecast or Google TV (Google Cast):** the Cast button appears on the Workout screen once the
  build has a Cast app ID. One-time setup, on your own Google account:
  1. Host `cast/receiver/index.html` over HTTPS where the Chromecast can load it, e.g. GitHub Pages
     (Settings > Pages for this repo, or a small public repo holding just that file). The Prometheus
     server is only on the tailnet, which the Chromecast isn't, so it can't host it.
  2. In the Google Cast SDK Developer Console (cast.google.com/publish, a one-time US$5 fee), add a
     **Custom Receiver** with that URL. It gives an app ID like `ABCD1234`.
  3. While the app is unpublished, register your Chromecast's serial number under Devices in the same
     console, then restart the Chromecast (registration takes about 15 minutes).
  4. Put the ID in `ios/Config/Cast.xcconfig` (`CAST_APP_ID = ABCD1234`), or in your git-ignored
     `ios/Team.xcconfig`, run `xcodegen`, and build. The first time you tap Cast, iOS asks to use the
     local network: allow it.
- The phone sends the receiver JSON on the `urn:x-cast:com.schwim23.forgelab` namespace when what's
  shown changes and every 10 seconds; times go as seconds left so the TV's clock doesn't matter.

### Apple Watch (M4)

- Starting a workout on the phone opens Forge Lab on the Watch, which runs a Functional Strength
  Training workout and mirrors it to the phone: heart rate and calories every few seconds, on the
  Workout screen and the Lock Screen. The Watch shows the move, its side and set, heart
  rate, zone, the timer and a button that does what the phone's does (**Done set**, **Left side done**,
  **Start**), and taps your wrist 5 seconds before each rest ends. Ending the workout on the phone ends it
  on the Watch, which saves one workout to Apple Health.
- **Apple Health without the Watch:** when no Watch workout is running at the end (no Watch, the app
  never opened on it, or it dropped out), the phone saves the Functional Strength Training workout
  itself, without heart rate. The summary says which one saved it, or why it couldn't.
- **Battery:** a running workout keeps the Watch awake with its heart-rate sensor on; with none
  running, watchOS puts the app to sleep (a Watch app can't close itself). So a workout always ends:
  with the phone's, with **End** on the Watch (the phone carries on), by itself after 30 minutes
  without the iPhone (if the phone started it), or after 3 hours. If the Watch missed the end, it's
  told when it reconnects.
- **No heart rate or calories on the Watch:** the Health sheet has a Write page and then a Read page,
  each with its own switches, all off to begin with. With Read left off the workout and its timer
  still run but no numbers come, and Health doesn't tell the app why. After 30 seconds without a
  heart rate the Watch and the phone say where to look: on the iPhone, Health > your picture > Apps >
  Forge Lab, turn on reading Heart Rate and Active Energy. Also check the iPhone's Watch app >
  Privacy > Heart Rate.
- **Getting the app onto the Watch:** the Watch must be registered for development once, or the
  install from the iPhone's Watch app starts and then falls back to "Install". With the iPhone on a
  cable and the Watch unlocked on your wrist, open Xcode > Window > Devices and Simulators until the
  Watch shows under the iPhone (accept "Trust" on the Watch), turn on Settings > Privacy & Security >
  Developer Mode on the Watch (it restarts), then pick the **ForgeLabWatch** scheme with the Watch as
  the destination and run once. After that the ForgeLab scheme installs both.
- Zones are shares of the max heart rate in Settings (`max_hr`); with none set, there are no zone
  minutes. The summary shows average and max heart rate, calories and minutes per zone, and they go
  to Prometheus with the finish.
- **First run on your devices:** open `ios/ForgeLab.xcodeproj` in Xcode and run the ForgeLab scheme on
  your iPhone once. Xcode, signed in with your Apple ID, registers the Watch app's ID and the HealthKit
  capability; `xcodebuild` alone can't. Then allow Health access on the phone and on the Watch.
- `-voiceEnabled NO` and `-watchEnabled NO` as launch arguments turn voice and the Watch off (the
  tap-through UI test uses both).

### Progress and history (M5)

- Weights come from double progression on your logged sets, and the 7-day (circuit moves) and 14-day
  (main lifts) variety rules read your real history, classes done elsewhere included, so a
  class on Friday moves Saturday's recommendation off legs. Log a class from Today.
- **History** lists sessions and classes; tap a move for its heaviest weight each day as a chart
  and every set. **Export CSV** (top right) shares `GET /export/workouts.csv`: one row per session or
  class with date, type, focus, minutes, run miles, average heart rate, calories, effort, energy and
  notes, the workout log's columns.
- After you save a workout, the summary shows the coach's review of that session (`POST
  /sessions/{id}/recap`): the AI coach's when it's on, the rules' otherwise.
  It can take a minute; the summary waits for it, and it's always in the Coach tab too.

### How a workout runs

- Build asks Prometheus for a plan; Start runs it **on the phone**: the plan is flattened into
  one card per set, run, hold, rest or stretch (`ForgeLab/Engine`), so Wi-Fi or a server restart
  never stops a workout.
- **Left and right:** a one-sided set is two cards, left side then right, with no rest between. The
  right side's reps and weight start from the left's, and the pair logs as one set (the lower of the
  two). Moves that alternate (dead bug, renegade row, walking lunge) stay one card that says so, and
  so do loaded carries. The list is `Sides` in `ForgeLab/Engine/Card.swift`.
- Rests and stretches start by themselves. Runs and holds wait for **Start**, except a run straight after
  a run. A run counts down distance / speed; **+** and **−** change the speed and recount the time left.
- Every set, run, skip, swap and note goes into a SwiftData queue with its own client id and is sent
  to `POST /sessions/{id}/events` whenever Prometheus answers (every 20 seconds, and on each change).
  Resending never logs twice. Today shows how many are waiting.
- The workout is saved on the phone after every change, so closing the app picks it up where it was.
- The top-left arrow hides the Workout screen; the workout carries on. A bar at the bottom of every
  tab shows the current move and goes back, as do tapping the Live Activity and reopening the app.
- Every button calls `WorkoutCommands` (`ForgeLab/Engine/WorkoutCommands.swift`), the protocol
  voice will drive in M3.

### Tests

```sh
cd ios
xcodebuild test -project ForgeLab.xcodeproj -scheme ForgeLab -destination 'platform=iOS Simulator,id=<simulator id>'
```

Any iPhone simulator on iOS 26 or later; `xcrun simctl list devices available` lists their ids.

That runs the engine and queue tests. Two more run only against a server you name, such as a copy of the
stack on the Mac (`cd server && docker compose -p forgelab-mac up -d --build db api`, then
`docker compose -p forgelab-mac exec api python -m app.tokens create mac-test`):

```sh
TEST_RUNNER_FORGE_TEST_SERVER=http://127.0.0.1:8081 TEST_RUNNER_FORGE_TEST_TOKEN=<token> xcodebuild test …
```

- `LiveServerTests`: a whole 30-minute session in simulated time through the real client and queue,
  then checks the server's history and that resending the events changes nothing.
- `LiveServerTests` also save a room-only travel profile and run a 20-minute session on it (bodyweight
  intervals, distance 0), draft a checklist from a sentence, shape a day and write a weekly review.
  With the coach off they check the rules fallback.
- `TapThroughTests` (UI): a whole session using only taps in the simulator. Add
  `TEST_RUNNER_FORGE_SCREENSHOTS=<folder>` to save a screenshot of each screen.
- `TwoUsersTests` (UI): the owner and someone new on one phone, each with a short workout, seeing only
  their own. The test server also needs `AUTH_DEV_LOGIN=true`; never set that on Prometheus.

### The API client

Generated, never hand-written: `ios/generate-api.sh` turns `shared/openapi.json` into
`ios/ForgeLab/Generated` (swift-openapi-generator, pinned in `ios/Tools`). Run it after the
server's `make openapi` changes that file.
