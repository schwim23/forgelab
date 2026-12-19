"""Makes a temporary key for one person, for testing the MCP server on your own computer:

    docker compose run --rm api python -m app.mcp_server.keys [user id]     (the owner, if you don't say)

The key is shown once. Only its hash goes in MCP_KEYS; take it out again to stop the key working.
"""

from __future__ import annotations

import secrets
import sys

from sqlalchemy import select

from ..auth import hash_token
from ..db import new_session
from ..models import User
from .auth import KEY_PREFIX


def main(argv: list[str]) -> int:
    with new_session() as db:
        people = db.scalars(select(User).where(User.disabled_at.is_(None)).order_by(User.id)).all()
    who = next((u for u in people if (str(u.id) == argv[0] if argv else u.is_owner)), None)
    if who is None:
        print("No such person. They are: " + ", ".join(f"{u.id} {u.name}" for u in people), file=sys.stderr)
        return 1
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    print(f"Key for {who.name}, shown only now:\n  {key}\n"
          f"In server/.env, after a comma if MCP_KEYS has one already:\n  MCP_KEYS={who.id}:{hash_token(key)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
