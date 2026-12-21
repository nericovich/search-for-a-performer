import argparse
import json
import re
import secrets
from uuid import UUID, uuid4

from auth import token_digest
from store import connect


def issue(subject, role):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,62}", subject) or subject == "legacy-reader":
        raise ValueError("Use a personal login containing 1–63 Latin letters, digits, dots, underscores or hyphens")
    token_id = uuid4()
    token = "sq_" + secrets.token_urlsafe(32)
    with connect() as connection:
        connection.execute(
            "INSERT INTO api_tokens (id, subject, role, token_digest) VALUES (%s, %s, %s, %s)",
            (token_id, subject, role, token_digest(token)),
        )
    return {"id": str(token_id), "subject": subject, "role": role, "token": token}


def revoke(token_id):
    with connect() as connection:
        record = connection.execute(
            """
            UPDATE api_tokens SET revoked_at = coalesce(revoked_at, now()) WHERE id = %s
            RETURNING id, subject, revoked_at
            """,
            (token_id,),
        ).fetchone()
    if record is None:
        raise ValueError("Unknown token ID")
    return record


def list_tokens():
    with connect() as connection:
        return connection.execute(
            "SELECT id, subject, role, created_at, revoked_at FROM api_tokens ORDER BY created_at",
        ).fetchall()


def main():
    parser = argparse.ArgumentParser(description="Manage personal Search Quality API tokens")
    actions = parser.add_subparsers(dest="action", required=True)
    new = actions.add_parser("issue")
    new.add_argument("--subject", required=True)
    new.add_argument("--role", required=True, choices=["reader", "editor", "publisher"])
    removal = actions.add_parser("revoke")
    removal.add_argument("id", type=UUID)
    actions.add_parser("list")
    args = parser.parse_args()
    try:
        if args.action == "issue":
            result = issue(args.subject, args.role)
        elif args.action == "revoke":
            result = revoke(args.id)
        else:
            result = list_tokens()
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
