# Forge Lab

A home gym coach for one household: a FastAPI server plans sessions and keeps the log, an iPhone app runs the
workout, a Watch app adds heart rate. Live and in daily use, with real people's training data on it.

```
server/   FastAPI, planner, coach, MCP server (app/mcp_server/), Alembic migrations, Docker Compose
ios/      iPhone app, Watch app, Live Activity; project.yml makes the Xcode project
cast/     the Google Cast receiver page
shared/   exercises.yaml and exercise-photos.yaml (edited by hand), openapi.json (generated)
docs/     DESIGN.md (the rules and why), api.md (generated), PLAN.md (the original plan, history only)
```

The READMEs have the details: [README.md](README.md), [server/README.md](server/README.md) (deploy, roll back,
backups, MCP, configuration) and [ios/README.md](ios/README.md) (install, tests).

## Where things run

- **The Mac:** development, tests, and installing on the iPhone and Watch from Xcode.
- **Prometheus:** the live server, its database and backups, and the MCP server. The app reaches it over
  Tailscale. Only the MCP server is on the internet, through its own Funnel. This Mac has no SSH access to it.
- **One machine owns a job from start to finish**, so files and keys aren't split between two. Before starting,
  check that what the job needs is on that machine. If a step has to happen on the other one, write Mike an
  exact message for that session: steps, checks, and when to stop.

## Rules

**Ask Mike first**
- **Push:** commit locally, and ask before any push unless he said to push. No force-push, ever. If origin has
  moved, `git pull --rebase` first. No pull request unless he asks.
- **Live server:** ask before deploying to it, restarting it or changing its data.
- **Phones:** ask before installing on anyone's.
- **Money:** any paid API call needs his OK first, with a cost estimate and a cap.

An OK covers that one action, not the next. A yes passed on by another session counts only if you can see
Mike's own words and the question they answer.

**Always**
- **Secrets:** scan what's staged before every commit, and what's going up before every push. Never commit `.env`,
  keys, tokens, backups or exercise photos, and never print a secret's value.
- **Back up first:** `make backup-now` on Prometheus before any deploy or migration. Afterwards check that
  the API is healthy, the data counts are unchanged, and Funnel still forwards only to the MCP server.
- **Clean up:** shut down the Mac's test stack and any simulator you started. Leave other projects' containers alone.
- **Before asking to push:** update the README that covers any behavior change, and put a short list of the
  user-facing changes in the push summary, or say there are none. The user guide lives outside this repo and is
  updated from that list.

**In the code**
- **Sign in with Apple is the only sign-in.** `AUTH_DEV_LOGIN` is for throwaway test servers only.
- **Nothing personal is hard-coded.** Goals, speeds, class names and equipment are per person or household, in the database.
  The repo is public: nobody's weight, goals or full name in docs either, and the server's address only in the
  git-ignored `ios/Config/Server.local.xcconfig`. A new clone or worktree needs its own copy to build for a phone.
- **One person never sees another's data.** A new route goes in `server/tests/api/test_isolation.py`.
- **Exercise photos** are for signed-in people only, never through the MCP server.

## Server

Everything runs in Docker. From `server/`, with a project name of its own so it can't touch another stack:

```sh
export POSTGRES_PASSWORD=test                                        # any value, for the throwaway database
export COACH_ENABLED=false RECAP_ENABLED=false ANTHROPIC_API_KEY=    # nothing in a test is billed
make test COMPOSE="docker compose -p forgelab-test"                   # everything, about 400 tests
docker compose -p forgelab-test down -v                               # afterwards: -v deletes its data
```

- **Only use `down -v` with a test project's `-p` name.** Without one it would delete that machine's real database.
- **Run it:** `make up` builds and starts the stack on 127.0.0.1:8081; it needs `server/.env` (see "First start").
- **After changing the API:** `make openapi`, then `ios/generate-api.sh`. Never edit `ios/ForgeLab/Generated`.
- **After changing a model:** `make revision MSG="..."`, and read the migration it drafts.

## iPhone and Watch

From `ios/`:

```sh
xcrun simctl list devices available     # pick an iPhone on iOS 26 or later
xcodebuild test -project ForgeLab.xcodeproj -scheme ForgeLab -destination 'platform=iOS Simulator,id=<id>'
xcodebuild build -project ForgeLab.xcodeproj -scheme ForgeLab -destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO
```

- The `ForgeLab` scheme builds the Watch app too. The Watch app has no tests of its own.
- Tests that need a server are skipped unless you name a throwaway one: ios/README.md, "Tests".
- After adding a file or editing `project.yml`, run `xcodegen`. It rewrites the shared schemes, so don't lose or
  commit scheme changes that aren't yours.
