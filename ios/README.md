# Forge Lab for iPhone and Apple Watch

SwiftUI, for iOS 26 and watchOS 26, built on a Mac with Xcode.

```
ForgeLab/         the iPhone app: Engine (the workout, voice), Data (sync, Watch, TV), Features (screens)
ForgeLabWatch/    the Watch app
ForgeLabWidgets/  the Live Activity
Shared/           what the targets share
Config/           the server's address and the Cast app ID
Spikes/           an old test app, not part of Forge Lab
```

## Install it

1. Make `ios/Team.xcconfig` (git-ignored) with one line: `DEVELOPMENT_TEAM = <your team ID>`. Sign in with
   Apple needs a paid team.
2. Make `ios/Config/Server.local.xcconfig` (git-ignored) with your server's address, on one line:
   `FORGE_SERVER = https:/$()/<machine>.<tailnet>.ts.net:8443`. The `$()` has to stay: `//` would start a comment.
3. Open `ForgeLab.xcodeproj`, pick the **ForgeLab** scheme and your iPhone, and Run. Xcode registers the app
   and its capabilities the first time.
4. On the phone, turn Tailscale on, then sign in with Apple. The first time you also need an invite code
   (see the [main README](../README.md)).
5. The first workout asks for Health, microphone and speech access. Allow Health on the Watch too. Readiness asks for
   three more types, when you tap Connect Apple Health on Today.

The project file is made from `project.yml`: after editing that, run `xcodegen` here.

**Which version is it?** Settings > Version shows the app's and the server's, such as `0.1 (78) · abc1234`: the version,
the number of commits, and the short commit (with a `+` if it was built with uncommitted changes). If the two aren't
from the same commit, it says so and which is older. The Watch shows its own under Start. The numbers come from git
when Xcode builds (`Tools/stamp-version.sh`); the version itself is `MARKETING_VERSION` in `project.yml`.

### On the Watch

The Watch app installs with the iPhone app. If it doesn't, register the Watch once:

1. With the iPhone on a cable and the Watch unlocked on your wrist, open Xcode > Window > Devices and
   Simulators and wait for the Watch to show under the iPhone. Accept "Trust" on the Watch.
2. On the Watch, turn on Settings > Privacy & Security > Developer Mode. It restarts.
3. Run the **ForgeLabWatch** scheme with the Watch as the destination. From then on ForgeLab installs both.

### On the TV

- **Apple TV:** during a workout, open Control Center > Screen Mirroring and pick it. It gets its own
  big-screen layout, not a copy of the phone.
- **Chromecast or Google TV:** needs a one-time setup, in [cast/README.md](../cast/README.md).

## How it works

- **The workout runs on the phone.** The plan comes from the server and is saved, so losing Wi-Fi or closing
  the app never loses a workout. Every set and run waits in a queue and is sent when the server answers;
  sending it twice doesn't log it twice.
- **Quick 10 and Stretch 5** (Today) run by the clock from the tap on Start, to the second. Finish a set early and the
  time goes to the rest; if it runs out first, log the reps during the rest. A stretch leaves a workout you've built
  ready to start. [docs/DESIGN.md](../docs/DESIGN.md), "Short sessions", says how they're built.
- **Saved workouts** (Today): workouts Claude or another AI app saved with the MCP server's `build_workout`, under the name they were given
  and labeled with the app that saved them ("From Claude"),
  until they're started or two weeks old. Each runs like any other, on the equipment it was built for, without changing
  your usual gym or the workout you have in Build. Its preview says if something asked for couldn't be done. They're kept on the phone, so one opens with no connection.
- **Deleting a workout:** swipe left on it in History. It goes for good, from the server too, and nothing counts it any
  more; a weekly review that did is written again without it. With no connection, the delete waits in the queue like everything else. If you end a workout by hand within five
  minutes, the summary also offers **Discard**. The copy in Apple Health stays, except one this phone saved for a
  workout you discard.
- **Exercise photos:** the Workout screen flips between a move's two photos, if it has them; ones made by AI say
  "AI image". They come from the
  server for the moves in your plan and their swaps, stay on the phone, and are deleted when you sign out.
- **Signing in:** the session is kept in the Keychain. The iPhone passes the person's account to the Watch,
  which makes no calls to the server.
- **Apple Health:** once connected, the app reads daily numbers (heart rate, heart rate variability, VO2 max, breathing
  rate, steps, distance, calories, exercise minutes, weight) and the workouts every app saved, and sends them to the
  server, for one person per phone. It does so when you open the app or come back to it, when you pull down on Today or
  Health, and in the background when something new is in Apple Health: iOS decides when, about hourly for most numbers
  and sooner for workouts. Not while the phone is locked, during a workout here, without Tailscale, or after you swipe
  the app away, until you open it again. The first time that's the whole history, newest first; if it's interrupted it carries
  on next time the app opens. Later, only what changed. The Health tab has the latest numbers, the activities and a chart
  for each number; an activity's heart rate chart is read on the phone and not sent. Someone who connected before
  activities were read keeps readiness as it was until they tap **Allow activities and more** there, as iOS has to ask.
  Today shows the readiness, and Build can ignore it for the day.
  Update the server before installing this app: an older server refuses the new numbers.
  `ForgeLab/Data/HeartSync.swift` does the syncing.
- **Voice** is recognized on the phone; no audio leaves it. With AirPods, just speak: "ten at fifty", "swap
  this", "how am I doing?". Without them, say "Coach" first, or change that in Settings > Voice. "Next" logs the set
  you're on as shown and goes to the next one; "done" logs it and rests. While the coach is talking, "Coach, pause" (or
  next, resume, skip) cuts in; anything else has to wait until it's finished.
  Music or a show playing on the phone gets quieter while the coach talks, then comes back up.
  `ForgeLab/Engine/VoiceGrammar.swift` has every command, and `ForgeLabTests/Fixtures/phrases.csv` tests
  them: add phrases it got wrong there.
- **The Watch** runs the workout that records heart rate and calories, and saves it to Apple Health. It shows the move
  you're on and, beside the workout's timer, a small countdown while a clock runs. Its button does what it says: Done
  set, Start, Next, or Resume when the workout is paused. A tap is sent until the iPhone confirms it, and counts once; if it
  hasn't arrived after 20 seconds, the button says "Not sent, tap again". With no
  Watch workout, the phone saves it without heart rate. A Watch workout ends with the phone's, with **End**
  on the Watch (the phone keeps telling it until it has, and again when it's back in reach), after 30 minutes without the iPhone if the phone started it, or after 3 hours.

## When something's wrong

- **Can't reach the server:** check that Tailscale is on, then Settings > Check the connection.
- **No heart rate:** on the iPhone, Health > your picture > Apps > Forge Lab, allow reading Heart Rate and
  Active Energy. Also check the Watch app > Privacy > Heart Rate.
- **No readiness or trends:** iOS doesn't tell the app when reading isn't allowed. On the iPhone, Health > your picture >
  Apps > Forge Lab, allow Resting Heart Rate, Heart Rate Variability and VO2 Max. Readiness needs about two and a half
  weeks of readings, 3 of them in the last 7 days.
- **Voice does nothing:** the line under the top bar of the Workout screen shows the mic, how loud it hears
  you, the words, and in orange what's stopping it. For more, open Console on the Mac, pick the iPhone and
  filter on the subsystem `com.schwim23.forgelab`.
- **Music stops during a workout:** the app keeps a short trace of the last one, with when other audio stopped and what the
  coach's audio was doing (nothing said or heard is in it). With the iPhone paired to this Mac:
  `xcrun devicectl device copy from --device <id> --domain-type appDataContainer --domain-identifier com.schwim23.forgelab.app --source Library/Caches/audio-trace.txt --destination audio-trace.txt`

## Tests

```sh
xcrun simctl list devices available     # pick an iPhone on iOS 26 or later
xcodebuild test -project ForgeLab.xcodeproj -scheme ForgeLab -destination 'platform=iOS Simulator,id=<id>'
```

The tests that use a real server are skipped unless you name one. They write to it, so use a throwaway copy
on this Mac, never the real one:

```sh
# in server/, with AUTH_DEV_LOGIN=true and COACH_ENABLED=false in this Mac's .env
docker compose -p forgelab-mac up -d --build db api
docker compose -p forgelab-mac exec api python -m app.owner_code
curl -X POST http://127.0.0.1:8081/auth/dev -H 'Content-Type: application/json' \
  -d '{"login":"owner","invite_code":"<code>"}'          # the answer has the token

# in ios/
TEST_RUNNER_FORGE_TEST_SERVER=http://127.0.0.1:8081 TEST_RUNNER_FORGE_TEST_TOKEN=<token> \
  xcodebuild test -project ForgeLab.xcodeproj -scheme ForgeLab -destination 'platform=iOS Simulator,id=<id>'

# afterwards, in server/: stop it and delete its data
docker compose -p forgelab-mac down -v
```

One test, for a workout saved by an AI app, needs one on that server: build a plan for that token (`POST /plans`), then set
its `options` in the database to include `{"saved_from": "mcp", "saved_by": "Claude", "name": "Push day"}`. Without one it's skipped.

`TEST_RUNNER_FORGE_SCREENSHOTS=<folder>` also saves a picture of each screen.

## The API client

`ForgeLab/Generated` is made from `shared/openapi.json`, never edited by hand. Run `./generate-api.sh` after
the server's `make openapi` changes that file.
