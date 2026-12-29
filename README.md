# Forge Lab

A home gym coach for one household. Pick a focus and a time, and it builds a session of lifting, short runs
and stretching from your own history, then coaches you through it by voice, with heart rate from the Apple
Watch and the workout on the TV if you like. Warm-ups and cool-downs fit what you train and change each time. Lifts go at your own pace, set by set; only holds, runs, rests and stretches have a clock. Short on time? Quick 10 is a ten-minute workout and Stretch 5 is
five minutes of stretching. Connect Apple Health and it makes the session easier when your heart data says you're worn out, and shows your VO2 max over time. A workout you build and save in Claude shows up on Today. Each person has their own workouts, goals and settings.

## How it fits together

| Part | What it does |
| --- | --- |
| **Server** (`server/`) | FastAPI and Postgres in Docker. Plans sessions with plain rules, keeps the log, and can ask Claude to shape a day or write a review. |
| **iPhone app** (`ios/`) | Runs the workout: cards, timers, voice, History. Works through a server outage and syncs later. |
| **Watch app** (`ios/ForgeLabWatch/`) | Heart rate, calories, the timer and a Done button. Talks only to the iPhone, never to the server. |
| **Cast receiver** (`cast/`) | The big-screen page for a Chromecast or Google TV. Apple TV needs nothing extra. |

The server listens only on its own machine and is reached over [Tailscale](https://tailscale.com), so
nothing is on the public internet, unless you choose to let Claude read your training: then one small
service is, which can read it, build workouts and add places to train. Everyone signs in with Apple, by invitation.

```
server/    the api, planner, migrations, backups
ios/       iPhone, Watch and Live Activity; ios/Spikes is an old test app
cast/      the Google Cast receiver page
shared/    exercises.yaml (the exercise library), its photo matches, openapi.json (generated)
docs/      DESIGN.md, PLAN.md (the original build plan), api.md (generated)
assets/    the logo and app icon sources
```

## Get started

1. **Server:** [server/README.md](server/README.md), "First start". You need Docker and Tailscale.
2. **App:** [ios/README.md](ios/README.md), "Install it". You need a Mac with Xcode and a paid Apple
   developer team.
3. **Sign in:** run `make owner-code` in `server/` and type the code as the invite code when you sign in
   with Apple. That makes your Apple account the owner's.

## Add someone to the household

1. **Invite:** the owner makes a code in the app, in Settings > Household. It's shown once, works once and
   lasts 7 days.
2. **Tailscale:** they install it on their iPhone and turn it on, with access to the server. In
   Tailscale's admin console, invite them to your tailnet or share just the server's machine.
3. **Install:** connect their iPhone to the Mac and run the app on it from Xcode.
4. **Sign in:** they sign in with Apple, type the code, and pick their goals. The code is only for the
   first time.

Removing someone in Settings > Household signs them out everywhere and keeps their data; a new invite brings
them back to it. For a lost phone, Settings > Phones signed in signs it out.

## Everyday jobs

| To | See |
| --- | --- |
| Deploy a change, or roll one back | [server/README.md](server/README.md), "Deploy" and "Roll back" |
| Restore a backup, or set up the encrypted off-site copies | [server/README.md](server/README.md), "Backups" |
| Run the tests | `make test` in `server/`; [ios/README.md](ios/README.md), "Tests" |
| Change an exercise | edit `shared/exercises.yaml`, then deploy |
| Get the exercise photos, or change a match | [server/README.md](server/README.md), "Exercise photos" |
| Let Claude read your training and build workouts | [server/README.md](server/README.md), "MCP server" |
| Change the API | `make openapi` in `server/`, then `ios/generate-api.sh` |
| Know why the planner did that | [docs/DESIGN.md](docs/DESIGN.md), and `server/app/planner/` |

`.env`, backups, the off-site keys, your server's address and your signing team are git-ignored. Keep it that way.
