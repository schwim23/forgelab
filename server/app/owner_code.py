"""A one-time code that makes someone's Sign in with Apple the owner's. Run on the server, for a new
server, or if the owner lost their Apple account:

    docker compose exec api python -m app.owner_code
"""

from __future__ import annotations

import sys

from sqlalchemy import select

from .db import _sessionmaker
from .models import User
from .signin.door import make_invite


def main() -> int:
    with _sessionmaker()() as db:
        _, code = make_invite(db, db.scalar(select(User).where(User.is_owner)), None, for_owner=True)
    print(code)
    print("Type it as the invite code when you sign in with Apple. It works once, for a day, and whoever "
          "uses it is the owner.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
