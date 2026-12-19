"""Device token CLI, run on Prometheus. A token made here signs in as the owner:

    docker compose exec api python -m app.tokens create iphone
    docker compose exec api python -m app.tokens list
    docker compose exec api python -m app.tokens revoke iphone
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone

from sqlalchemy import select

from .auth import hash_token, new_token
from .db import _sessionmaker
from .models import DeviceToken, User


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.tokens")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("create", help="create a token and print it once").add_argument("name")
    sub.add_parser("list", help="list token names")
    sub.add_parser("revoke", help="revoke a token by name").add_argument("name")
    args = parser.parse_args(argv)

    with _sessionmaker()() as db:
        if args.cmd == "create":
            if db.scalar(select(DeviceToken).where(DeviceToken.name == args.name)):
                print(f"A token named {args.name!r} already exists; revoke it or pick another name.",
                      file=sys.stderr)
                return 1
            owner = db.scalar(select(User.id).where(User.is_owner))
            token = new_token()
            db.add(DeviceToken(user_id=owner, name=args.name, token_hash=hash_token(token)))
            db.commit()
            print(token)
            print(f"Token for {args.name!r}. It is shown only this once; enter it in the app.",
                  file=sys.stderr)
        elif args.cmd == "list":
            for t in db.scalars(select(DeviceToken).order_by(DeviceToken.id)):
                state = f"revoked {t.revoked_at:%Y-%m-%d}" if t.revoked_at else "active"
                print(f"{t.name}\tcreated {t.created_at:%Y-%m-%d}\t{state}")
        elif args.cmd == "revoke":
            t = db.scalar(select(DeviceToken).where(DeviceToken.name == args.name))
            if not t or t.revoked_at:
                print(f"No active token named {args.name!r}.", file=sys.stderr)
                return 1
            t.revoked_at = datetime.now(timezone.utc)
            db.commit()
            print(f"Revoked {args.name!r}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
