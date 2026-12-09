"""Administer firms (tenants) and their members (docs/31-tenancy.md).

Usage:
  uv run python -m scripts.manage_tenants create <tenant_id> "<Name>" [--residency ng|us]
  uv run python -m scripts.manage_tenants list
  uv run python -m scripts.manage_tenants add-user <tenant_id> <username> [--role admin|lawyer|reviewer]
  uv run python -m scripts.manage_tenants reset-link <username>

Accounts are created with `scripts.add_user`, which also places the account
in a tenant; this command creates tenants and adds a membership or changes its
role. It does not move an account: a second membership leaves the first in
place, and login (and every admin action, docs/43) uses the first. A user is
in one tenant today.

`reset-link` is how an admin's password is reset: the API refuses one admin
resetting another (docs/43). It works for any user, ends their sessions and
old password at once, and prints the link once; hand it over yourself. The
user sees afterwards that "(operator)" issued it.
"""

import argparse
import sys

from policy_advisor import tenancy
from policy_advisor.api import one_time_links as links


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create")
    p.add_argument("tenant_id")
    p.add_argument("name")
    p.add_argument("--residency", choices=["ng", "us"])
    sub.add_parser("list")
    p = sub.add_parser("add-user")
    p.add_argument("tenant_id")
    p.add_argument("username")
    p.add_argument("--role", choices=list(tenancy.ROLES), default="lawyer")
    p = sub.add_parser("reset-link")
    p.add_argument("username")
    args = parser.parse_args(argv)

    if args.command == "create":
        try:
            tenancy.create_tenant(args.tenant_id, args.name, residency=args.residency)
        except tenancy.ResidencyNotHonoured as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 1
        print(f"tenant {args.tenant_id} ready")
    elif args.command == "list":
        for tenant in tenancy.list_tenants():
            print(tenant)
    elif args.command == "reset-link":
        home = tenancy.membership(args.username)
        if home is None:
            print(f"refused: {args.username} is not in a firm", file=sys.stderr)
            return 1
        issued = links.reset_link(
            args.username, home.tenant_id, created_by=links.OPERATOR, allow_admin=True
        )
        print(f"{args.username} is logged out and their old password no longer works.")
        print(f"Link (works once, until {issued.expires_at.isoformat()}):")
        print(f"  /#/set-password/{issued.token}")
    else:
        tenancy.add_user_to_tenant(args.username, args.tenant_id, args.role)
        print(f"{args.username} is a {args.role} in {args.tenant_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
