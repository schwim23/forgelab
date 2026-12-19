"""Which AI clients are connected, and cutting them off:

    docker compose run --rm api python -m app.mcp_server.connections             (list them)
    docker compose run --rm api python -m app.mcp_server.connections off 3       (or: off all)
"""

from __future__ import annotations

import sys
from datetime import timedelta

from sqlalchemy import select, update

from ..auth import now
from ..db import new_session
from ..models import OAuthGrant, User
from .store import REFRESH_DAYS


def main(argv: list[str]) -> int:
    live = (OAuthGrant.revoked_at.is_(None), OAuthGrant.last_used_at > now() - timedelta(days=REFRESH_DAYS))
    with new_session() as db:
        if len(argv) == 2 and argv[0] == "off" and (argv[1] == "all" or argv[1].isdigit()):
            which = [] if argv[1] == "all" else [OAuthGrant.id == int(argv[1])]
            cut = db.execute(update(OAuthGrant).where(OAuthGrant.revoked_at.is_(None), *which).values(revoked_at=now()))
            db.commit()
            print(f"Disconnected {cut.rowcount}.")
            return 0 if cut.rowcount or argv[1] == "all" else 1
        if argv:
            print(__doc__, file=sys.stderr)
            return 1
        rows = db.execute(select(OAuthGrant, User.name).join(User, OAuthGrant.user_id == User.id).where(*live)
                          .order_by(OAuthGrant.id)).all()
    for g, name in rows:
        print(f"{g.id:>4}  {name}  {g.client_name}  since {g.created_at:%Y-%m-%d}, last used {g.last_used_at:%Y-%m-%d}")
    print(f"{len(rows)} connected." + (" To cut one off: make mcp-disconnect ID=<number>, or ID=all" if rows else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
