# Forge Lab server

Everything runs in Docker; nothing is installed on the host. Run every command here from `server/`.

| Container | Job |
| --- | --- |
| `api` | FastAPI, the planner and the coach, on `127.0.0.1:8081` only |
| `db` | Postgres 17, in the `forgelab_pgdata` volume, with no published port |
| `backup` | A nightly database dump into `backups/` |
| `offsite` | A daily encrypted copy of the dumps to S3, once it's set up |
| `mcp` | MCP server for Claude, only when you start it: see "MCP server" |
| `mcp-tailscale` | Puts `mcp` on the internet, only when you start it |

Each time `api` starts it runs the database migrations and loads `shared/exercises.yaml`.

## First start

```sh
cp .env.example .env
sed -i "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(openssl rand -hex 24)/" .env
id -u; id -g                       # if these aren't 1000, set BACKUP_UID and BACKUP_GID in .env
make up
curl http://127.0.0.1:8081/health  # {"status":"ok","db":"ok",...}
make owner-code                    # the invite code for the owner's first Sign in with Apple
```

The owner code is printed once, works once and lasts a day. Whoever uses it becomes the owner, with
everything already there, so it's also the way back in if the owner loses their Apple account.

Then put it on the tailnet with a real HTTPS certificate (never with Funnel, which is public; only the MCP
server may use that, below):

```sh
tailscale serve status             # check that nothing else uses the port
tailscale serve --bg --https=8443 http://127.0.0.1:8081
```

The address is `https://<machine>.<tailnet>.ts.net:8443`; the app takes it from
`ios/Config/Server.local.xcconfig`, which git ignores (ios/README.md, "Install it").

## Deploy

```sh
make backup-now
git pull --ff-only
make up
curl http://127.0.0.1:8081/health  # "commit" is the one you just pulled
make logs                          # if it isn't healthy
```

`make` puts the commit and the number of commits in the image, and `/health` reports them. The app shows them in
Settings > Version, next to its own, with a note if they differ. An image built without `make` doesn't know its commit.

Not around 03:15, when the nightly dump holds the tables.

**When the move library or the MCP tools changed**, the MCP server needs the new version too. Stop it first, so the old
one never builds from a library it doesn't know: `make mcp-down`, `make up`, then `make mcp-up`.

**Adding TRX to the home gym.** The update only adds the checkbox; nobody's profile changes. Put the new app on the
phones first: an older one doesn't know which TRX moves are done one side at a time. Then, once, tick it for home:

```sh
make home-add KIT=trx      # only the `home` profile, and safe to run twice
```

Everyone who trains with the home profile gets TRX moves from then on.

**Apple-only sign-in (migration 0010)** deletes the old sign-in tokens. First see that the owner's phone says
"Signed in with Apple" in Settings, and put the new app on the phones before updating the server: the new
app works with the server before it, but the old app can't show its sign-in screen on the new server.
Phones already signed in with Apple stay signed in.

## Roll back

If the update added no migration, check out the old version and run `make up`. If it did, undo the
migration with the new version first:

```sh
make backup-now
docker compose stop api
docker compose run --rm api alembic downgrade <revision>   # the old version's last one, e.g. 0009
git checkout <old commit>
make up
```

Going back past 0010 doesn't bring the deleted tokens back. Going back past 0005, to before
there were users, is refused once a second person has joined: restore a dump instead.

## Backups

`backup` dumps the database at 03:15 and keeps 14 days; `make backup-now` makes one at once.

**Try a dump** without touching the live database:

```sh
docker compose exec -T db createdb -U forgelab forgelab_restore_test
docker compose exec -T db pg_restore -U forgelab -d forgelab_restore_test --no-owner < backups/<file>.dump
docker compose exec -T db psql -U forgelab forgelab_restore_test -c "select count(*) from sessions"
docker compose exec -T db dropdb -U forgelab forgelab_restore_test
```

**Restore it.** This replaces everything in the database:

```sh
make backup-now
docker compose stop api
docker compose exec -T db psql -U forgelab forgelab -c "drop schema public cascade; create schema public"
docker compose exec -T db pg_restore -U forgelab -d forgelab < backups/<file>.dump
make up                            # also migrates an older dump forward
```

To stay on an older version, check it out before `make up`.

### Off-site copies

`offsite` copies the dumps to S3 at 03:45 and keeps 60 days. rclone encrypts names and contents first. Its
config, `rclone/rclone.conf`, is git-ignored; until it exists the container only logs that it isn't set up.

1. **Bucket:** make a private S3 bucket with versioning on, and a lifecycle rule that permanently deletes
   noncurrent versions after 30 days. Versioning means a stolen key can't destroy the backups.
2. **Key:** make an IAM user with no console access, an access key, and only this policy:

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       { "Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::BUCKET" },
       { "Effect": "Allow",
         "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject",
                    "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"],
         "Resource": "arn:aws:s3:::BUCKET/*" }
     ]
   }
   ```

3. **Set up:** `make offsite-setup` asks for the bucket, the key and two encryption passwords. **Save both
   passwords in a password manager:** without them the copies can't be read. `FORCE=1` starts over.
4. **Check:** `make offsite-now` should end with "N dumps off-site". A failed copy ends with "S3 copy FAILED"
   instead, also in `docker compose logs offsite` for the nightly one.

To get one back, then restore it as above:

```sh
make offsite-list
mkdir -p restore
docker compose run --rm --entrypoint rclone -v "$PWD/restore:/restore" offsite \
  copy forgelab-crypt:<file>.dump /restore/
```

On a new machine, run `make offsite-setup` first, with the same bucket and the same two passwords.

## Exercise photos

Two photos, the two ends of the move, for the moves that have a match in
[free-exercise-db](https://github.com/yuhonas/free-exercise-db). Its photos aren't confirmed to be public
domain, so they aren't in this repository, and only signed-in people get them, from `api`. The `mcp`
container, the one the internet can reach, has neither the photos nor a route to them. Keep it that way.

```sh
make photos    # after the first deploy, and after a deploy that changes the matches
```

It downloads about 10 MB into the `photos` volume, from one fixed commit, and keeps only files that match
`shared/exercise-photos.sha256`. Run again, it gets what's missing and deletes what's no longer used. The
volume isn't backed up; this makes it again.

### AI images

Moves with no match can have two AI-made images instead. Nothing here makes them; put them in the `photos` volume
by hand, named for the move's id in `shared/exercises.yaml`:

```
ai/<move id>/0.jpg    the start
ai/<move id>/1.jpg    the end
```

- The app marks them "AI image", and they're for signed-in people only, like the photos.
- Only moves under `none` in `shared/exercise-photos.yaml` use them, and only with both files there.
- `make photos` leaves `ai/` alone and says how many moves have them. Phones fetch new ones by themselves.
- **Keep the originals somewhere else.** The volume isn't backed up and nothing here can make them again.

```sh
docker compose cp ai api:/photos/     # a local folder laid out as above
```

### Changing a match

Look at both photos first, then edit `shared/exercise-photos.yaml`. Every move is either
under `photos` or under `none` with the reason. Then write the new checksums, and see in `git diff` that only the
lines you expect changed:

```sh
make build
docker compose run --rm --no-deps -T api python -m app.photos lock > ../shared/exercise-photos.sha256
```

## Health data

Anyone who connects Apple Health in the app has two things here. [docs/DESIGN.md](../docs/DESIGN.md), "Readiness and
trends from Apple Health" and "Activities and daily numbers", has the rules.

- `heart_days`: a number a day for resting, average and highest heart rate, heart rate variability, VO2 max, breathing
  rate, steps, active calories, exercise minutes, walking and running distance, and weight.
- `activities`: their workouts from every app that saves to Apple Health. No routes or locations.

Where it goes besides this server:

- **Backups:** it's in every dump, and in the encrypted off-site copies.
- **The Claude API,** with the coach on: weekly averages of resting heart rate, HRV and VO2 max in the weekly review, and
  the word good, fair or low when the coach shapes a day. None of the other numbers, and no activities. Nothing with `COACH_ENABLED=false`.
- **The MCP server:** an AI client someone connected can read all of that person's.

Logs never have any of it. "Stop reading Apple Health" in the app keeps what's here; nothing in the app deletes it yet.

## MCP server

A separate process that lets an AI client, such as Claude Duet, read one person's training, build them workouts, and
add places to train. It speaks MCP over Streamable HTTP at `/mcp`. `make up` doesn't start it.

| Tool | What it does |
| --- | --- |
| `get_profile` | Goals, program, equipment, recent body weight |
| `list_workouts` | Recent workouts: exercises, sets, weights, and how they felt |
| `get_week_summary` | A week's training load next to the one before, the streak, lifts going up or stalled, average resting heart rate, HRV and VO2 max |
| `get_readiness` | How recovered they are today and why, and those three numbers over time |
| `list_activities` | Workouts from every app in Apple Health with Forge Lab's own, by date and type, with totals |
| `get_health_stats` | The daily numbers from Apple Health between two dates, by day or week |
| `get_coach_notes` | The latest weekly review |
| `build_workout` | The coach builds today's workout as it does for the app, or to the structure, speeds and limits they ask for. Saves it only with `save` |
| `create_equipment_profile` | Adds a place to train, such as a hotel gym, with notes. Shows it first, then saves |

The last two can save things, and nothing else can:

- `create_equipment_profile` takes two calls. The first saves nothing and returns what it would save, with a code; only
  that code, for those exact details, saves it. It replaces a profile only with `overwrite`, only one that same person
  made, and never the home gym. Profiles are the household's, as in the app: everyone can use them.
- `build_workout` keeps what it built for two hours, so saving it later saves the one they saw, to the last detail. That
  goes for the same request sent again with `save`, too: the coach could answer it differently a second time. Saving with
  real changes builds a new one and doesn't save it until it's been shown. A saved one
  shows on Today in that person's app (`GET /plans/saved`) until it's started or 14 days old, under its `name`, or the
  focus and place if it's given none. It has the same warm-up and cool-down as the app's own. The app says which AI app
  saved it, "From Claude" say: the name that app registered with when it was connected, tidied and cut to 40 characters, or
  "From your AI assistant" if it gave none. The name is only a label; it proves nothing.
- A structure goes in its own fields: `minutes` (5 to 120; under 20 the warm-up and cool-down are shorter, under 6 there are none), `run_type`, `run_miles`, `strength`, `circuit`, `finisher`,
  `incline_walk`, `strength_areas` and `lifts`. `notes` only reach the coach and don't change the structure; if they seem
  to ask for one, the tool says so. `description` is written from the plan that was built, and `couldnt_do` lists
  anything asked for that isn't in it, and why. To change a workout, pass its `workout_id` with the changes: it's built
  again from the earlier request, as a new one, and one already saved stays. [docs/DESIGN.md](../docs/DESIGN.md), "A
  structure you ask for", has the rules.
- It looks at that person's own last workouts: no main lift or other move from the last two sessions or 7 days, and, if no
  focus is given, other muscles than the last session's. What's asked for by name comes first, so `focus`, `lifts` and
  `strength_areas` can repeat yesterday's. A workout that's saved but not started doesn't count as done.
- Speeds are exact, on the treadmill: `run_mph` for running and `walk_mph` for every walk. `run_type` `walk` is one
  continuous walk, and `none` leaves out the warm-up's jog too.
- Limits are what they can't or don't want to do. `limits` takes their own words, which the coach reads;
  `no_running`, `no_impact`, `seated_only`, `upper_body_only`, `cardio` (`bike` or `none`) and `avoid` (moves by name or
  kind) hold without it. Those moves are out of every part and of the swaps the phone offers later, and `kept_out` lists
  what was kept out. If the coach can't read the words, plain ones ("no jogging, no lunges") still count, and
  `couldnt_do` says that the rest wasn't read. Changing a workout only adds limits; to
  drop one, build a new workout.
- Limits belong to one workout of one person. They aren't remembered for the next one, and their words aren't stored:
  a saved plan keeps only what was left out.
- With the coach on, each build is a paid Claude call, like one in the app: at most 20 a day each, then the plain rules
  build. For that the MCP container has `ANTHROPIC_API_KEY`.
- Connections made before these tools can only read. Disconnect and connect again to allow them.

**Signing in** is OAuth 2.1, as the MCP spec asks: Claude sends the person to a page here that says who's asking, then
to Sign in with Apple, and gets tokens for that one person. It only lets in people who already use the app; nobody can
join from here.

- An access token lasts 30 minutes. A refresh token works once and gives a new pair; if an old one turns up again, the
  connection is cut. After 30 days unused, they sign in again. Only hashes are stored.
- Claude says who it is with the document it publishes on claude.ai, or registers itself. Either way it can only send
  people back to `MCP_REDIRECT_URIS`.
- Codex, from ChatGPT, says who it is with its document on chatgpt.com
  (`https://chatgpt.com/oauth/codex/client.json`) and is sent back to itself on the person's own computer:
  `http://127.0.0.1` or `http://localhost`, on any port, at the path its document names. Only a document on claude.ai
  or chatgpt.com (`DOCUMENT_HOSTS` in `app/mcp_server/clients.py`) can ask for that; a client that registers itself
  can't. The page says "An app on this computer". To connect, add `<MCP_PUBLIC_URL>/mcp` as a server in Codex
  and sign in when it opens the browser, on the same computer.
- ChatGPT on the web (and the ChatGPT mode of its desktop app) connects from OpenAI's servers. It says who it is with
  `https://chatgpt.com/oauth/client.json` and is sent back to `https://chatgpt.com/connector_platform_oauth_redirect`,
  the one address it uses with a server that names itself in every answer (RFC 9207), as this one does. That address is
  allowed only for a document on chatgpt.com (`OFFICIAL_REDIRECTS` in `app/mcp_server/clients.py`), not for a client
  that registers itself, and needs nothing in `MCP_REDIRECT_URIS`. Its document prefers `private_key_jwt` but also
  lists `none`, the only way this server takes, so it uses that. To connect, add `<MCP_PUBLIC_URL>/mcp` in ChatGPT as
  a custom app or connector with OAuth, then sign in. Where that is depends on the plan and ChatGPT's version
  (developer mode under Settings, Apps, Advanced settings, or chatgpt.com/plugins); some plans allow only reading.
- Removing someone from the household cuts their connections at once.
- `make mcp-connections` lists who has connected what; `make mcp-disconnect ID=3` cuts one off, `ID=all` all of them.
- Requests are limited per address. `make mcp-logs` shows each request and tool call: who, which tool, how long, and
  whether it worked. Never what was asked, the answer, or a token.

It has three database logins of its own (`app/mcp_server/role.py`): `forgelab_mcp` reads what the tools need and changes
nothing, `forgelab_oauth` keeps the sign-ins, and `forgelab_write` adds plans and adds or replaces equipment profiles.
The last two can't see any training. It won't start on a login that can do more.

**Set it up:**

1. In the Apple developer account, make a Services ID with Sign in with Apple, grouped with the app's App ID, with the
   return URL `<MCP_PUBLIC_URL>/oauth/apple/callback`. Make a Sign in with Apple key for the same App ID.
2. Fill in the `MCP_` lines of `.env` (`.env.example` says how). Keep the `.p8` file out of the repo.
   `scripts/mcp-env-check.sh` checks them, and `TS_AUTHKEY` below, without showing any.
3. Run:

```sh
make backup-now
make up                            # makes the tables
make mcp-role                      # the three logins
make mcp-up                        # http://127.0.0.1:8082/mcp
make mcp-logs
```

**Put it on the internet.** Claude has to reach it from outside, on port 443. `mcp-tailscale` is a Tailscale machine of
its own, `forgelab-mcp`, with Funnel on that port. Everything that comes in goes to the MCP server: the API isn't
published, the database is out of its reach, and this computer's own Tailscale settings don't change.

1. In Tailscale's access controls, let that machine and no other use Funnel, then make a single-use auth key with the
   tag `tag:forgelab-mcp` and set `TS_AUTHKEY`:

   ```
   "tagOwners": {"tag:forgelab-mcp": ["autogroup:admin"]},
   "nodeAttrs": [{"target": ["tag:forgelab-mcp"], "attr": ["funnel"]}],
   ```

2. Set `MCP_PUBLIC_URL=https://forgelab-mcp.<tailnet>.ts.net`, and run `make mcp-up` again if it was running.
3. `make mcp-public`. The name can take ten minutes to work everywhere. If Tailscale called it `forgelab-mcp-1`, an old
   machine has the name: remove that one first, because sign-in only works at exactly `MCP_PUBLIC_URL`.
4. Take `TS_AUTHKEY` out of `.env`. It's spent.

`make mcp-public-status` shows what is public; `make mcp-private` takes it off the internet.

**Connect Claude:** in claude.ai, Customize > Connectors > Add > Add custom connector, with the address
`https://forgelab-mcp.<tailnet>.ts.net/mcp`. Then Connect, and sign in with the Apple account the app uses.

Run `make mcp-role` again after changing the tables the logins use (after `make up`, which makes the tables, and before
`make mcp-up`, or the tools fail), or after restoring onto a new machine, where the
restore first complains that they don't exist. `make mcp-down` stops it. Run only one at a time: sign-ins under way are
kept in memory.

The code is in `app/mcp_server/`; `build_auth()` in `auth.py` is where the sign-in plugs in, and the tools don't know
how someone signed in. The tests (`tests/api/test_mcp.py`, `test_mcp_oauth.py`, `test_mcp_write.py`) stand in for Apple and claude.ai.

## Configuration

Set in `.env`, then `make up`. Only `POSTGRES_PASSWORD` is required.

| Variable | Default | What it does |
| --- | --- | --- |
| `POSTGRES_USER`, `POSTGRES_DB` | `forgelab` | The database's user and name; the commands here assume these |
| `POSTGRES_PASSWORD` | none | The database password |
| `API_PORT` | 8081 | The port on 127.0.0.1 |
| `TZ` | America/New_York | What "today" means, and the backup times |
| `BACKUP_AT`, `BACKUP_KEEP_DAYS` | 03:15, 14 | The nightly dump, and how long it's kept |
| `BACKUP_UID`, `BACKUP_GID` | 1000 | Who owns the files in `backups/` |
| `OFFSITE_AT`, `OFFSITE_KEEP_DAYS` | 03:45, 60 | The off-site copy, and how long it's kept |
| `APPLE_BUNDLE_ID` | the app's id | Sign in with Apple accepts only this app |
| `AUTH_DEV_LOGIN` | false | A test login that checks nothing. Never true on a real server |
| `COACH_ENABLED`, `ANTHROPIC_API_KEY` | false, none | The AI coach needs both. Claude API calls cost money |
| `COACH_MODEL` | claude-opus-5-5 | Which Claude model |
| `COACH_EFFORT`, `COACH_TIMEOUT_S` | medium, 25 | How hard it thinks, and when to give up |
| `MCP_DB_PASSWORD`, `MCP_OAUTH_DB_PASSWORD`, `MCP_WRITE_DB_PASSWORD` | none | The MCP server's three database logins |
| `MCP_PORT` | 8082 | The MCP server's port on 127.0.0.1 |
| `MCP_PUBLIC_URL` | http://127.0.0.1:8082 | Its address for the world: https, no path. It answers to no other name |
| `MCP_REDIRECT_URIS` | Claude's | Where a sign-in may send someone back to, comma-separated and exact. Codex's own-computer address needs nothing here |
| `MCP_APPLE_SERVICES_ID`, `MCP_APPLE_TEAM_ID`, `MCP_APPLE_KEY_ID`, `MCP_APPLE_KEY` | none | Sign in with Apple on the web |
| `TS_AUTHKEY`, `MCP_TAILSCALE_NAME` | none, forgelab-mcp | For `make mcp-public`: the key for the first start, and its name |
| `COACH_WEEKLY_HOUR` | 18 | The hour of Sunday's review; -1 turns it off |

With the coach off, or when a call fails, the plain rules do its jobs. `GET /coach/status` says which and why;
docs/DESIGN.md, "The AI coach on the server", says what the coach may change.

## Tests

```sh
make test        # everything, on a throwaway forgelab_test database
make test-unit   # the planner only, no database
```

The coach is faked in the tests, so they never call Claude.

## Working on the code

- **API:** after changing it, `make openapi` rewrites `shared/openapi.json` and `docs/api.md`. Then run
  `ios/generate-api.sh` for the app.
- **Migrations:** `make revision MSG="add something"` compares the models with the database, which has to be
  up to date, and writes a draft in `migrations/versions/`. Read it before you keep it.
- **Personal data:** `app/db.py` limits every ORM query on a `UserOwned` table to the signed-in person. It
  can't see inside raw SQL, so don't use `text()` on those tables. `tests/api/test_isolation.py` fails
  if a route isn't covered.
- **Adding an exercise:** put it in `shared/exercise-photos.yaml` too, with its match or why it has none.
- **Nothing personal in code:** goals, speeds, class names and the home gym are data.
  `tests/api/test_personal_settings.py` guards this.
- **Planner:** `app/planner/` is pure functions with no database. The rules are in docs/DESIGN.md.
- **Equipment:** the home gym is the `home` profile, which its owner changes with `PUT /profiles/home`.
  Travel profiles are made in the app. `make home-add KIT=trx` ticks one thing for home and leaves the rest.
- **Suspension straps** are opt-in (`OPT_IN_KIT`): their moves need `trx` on the profile, even where nothing is filled in.
