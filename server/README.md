# Forge Lab server

Everything runs in Docker; nothing is installed on the host. Run every command here from `server/`.

| Container | Job |
| --- | --- |
| `api` | FastAPI, the planner and the coach, on `127.0.0.1:8081` only |
| `db` | Postgres 17, in the `forgelab_pgdata` volume, with no published port |
| `backup` | A nightly database dump into `backups/` |
| `offsite` | A daily encrypted copy of the dumps to S3, once it's set up |
| `mcp` | Read-only MCP server, only when you start it: see "MCP server" |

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

Then put it on the tailnet with a real HTTPS certificate (never with Funnel, which is public):

```sh
tailscale serve status             # check that nothing else uses the port
tailscale serve --bg --https=8443 http://127.0.0.1:8081
```

The address is `https://<machine>.<tailnet>.ts.net:8443`; the app takes it from
`ios/Config/Server.xcconfig`.

## Deploy

```sh
make backup-now
git pull --ff-only
make up
curl http://127.0.0.1:8081/health
make logs                          # if it isn't healthy
```

Not around 03:15, when the nightly dump holds the tables.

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
4. **Check:** `make offsite-now` should end with "N dumps off-site".

To get one back, then restore it as above:

```sh
make offsite-list
mkdir -p restore
docker compose run --rm --entrypoint rclone -v "$PWD/restore:/restore" offsite \
  copy forgelab-crypt:<file>.dump /restore/
```

On a new machine, run `make offsite-setup` first, with the same bucket and the same two passwords.

## MCP server

A separate process that lets an AI client, later Claude Duet, read one person's training. It speaks MCP over Streamable
HTTP at `/mcp` and can't change anything. `make up` doesn't start it.

| Tool | What it reads |
| --- | --- |
| `get_profile` | Goals, program, equipment, recent body weight |
| `list_workouts` | Recent workouts: exercises, sets, weights, and how they felt |
| `get_week_summary` | A week's training load next to the one before, the streak, lifts going up or stalled |
| `get_coach_notes` | The latest weekly review |

**It's for local testing only so far.** Each person gets a temporary key that never runs out, so don't put it on the
tailnet or the internet until it has OAuth.

**Run it** next to a running stack:

```sh
# set MCP_DB_PASSWORD in .env (openssl rand -hex 24), then:
make mcp-role                      # its own database login, which can only read what the tools need
make mcp-key                       # the owner's key, shown once; make mcp-key FOR=2 for user 2
# put the MCP_KEYS line it prints in .env, then:
make mcp-up                        # http://127.0.0.1:8082/mcp
make mcp-logs
make mcp-down
```

To stop a key working, take it out of `MCP_KEYS` and run `make mcp-up`. Removing someone from the household stops theirs
at once. Run `make mcp-role` again after changing the tables it reads, or after restoring onto a new machine, where the
restore first complains that the login doesn't exist.

**Try it from Claude Code** on the same computer, then take it out again (the key is kept in `~/.claude.json`):

```sh
claude mcp add --transport http forgelab http://127.0.0.1:8082/mcp --header "Authorization: Bearer <key>"
claude mcp list                    # forgelab should say Connected
claude mcp remove forgelab
```

Then ask Claude something like "how was my training this week?". `make test` covers the server itself
(`tests/api/test_mcp.py`).

The code is in `app/mcp_server/`. For OAuth, only `build_auth()` in `auth.py` changes; the tools don't know how
someone signed in.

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
| `MCP_DB_PASSWORD`, `MCP_KEYS` | none | The MCP server's database login, and its temporary keys |
| `MCP_PORT` | 8082 | The MCP server's port on 127.0.0.1 |
| `MCP_ALLOWED_HOSTS` | 127.0.0.1, localhost | Names the MCP server answers to, comma-separated; `:*` is any port |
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
- **Nothing personal in code:** goals, speeds, class names and the home gym are data.
  `tests/api/test_personal_settings.py` guards this.
- **Planner:** `app/planner/` is pure functions with no database. The rules are in docs/DESIGN.md.
- **Equipment:** the home gym is the `home` profile, which its owner changes with `PUT /profiles/home`.
  Travel profiles are made in the app.
