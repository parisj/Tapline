"""Users on the command line: to create the first administrator, and to help someone who is locked out.

pixi run user add ada --role admin
pixi run user password ada
pixi run user list
"""

from __future__ import annotations

import argparse
import sys

from dotenv import load_dotenv

from src.access.accounts import COMMAND_LINE, Accounts, RefusedError, Role
from src.access.store import Store, default_path


def main(argv: list[str] | None = None) -> int:
    """Run one command and return its exit code."""
    parser = argparse.ArgumentParser(prog="user", description="Manage the users of the dashboard.")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="create a user and print the first password")
    add.add_argument("name")
    add.add_argument("--role", choices=[role.value for role in Role], default=Role.VIEWER.value)
    password = commands.add_parser("password", help="give a user a new password and print it")
    password.add_argument("name")
    commands.add_parser("list", help="show all users")
    arguments = parser.parse_args(argv)

    load_dotenv()
    accounts = Accounts(Store(default_path()))
    if arguments.command == "list":
        for user in accounts.users():
            sys.stdout.write(f"{user.name}  {user.role.value}{'' if user.is_active else '  switched off'}\n")
        return 0
    try:
        if arguments.command == "add":
            first = accounts.create(arguments.name, Role(arguments.role), COMMAND_LINE)
        else:
            first = accounts.reset_password(arguments.name, COMMAND_LINE)
    except RefusedError as error:
        sys.stderr.write(f"{error}.\n")
        return 1
    sys.stdout.write(f"Password of {arguments.name}: {first}\nIt has to be changed when signing in.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
