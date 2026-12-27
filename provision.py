"""Run from a private local terminal. Never accept passwords via argv."""

import getpass
import sys
import warnings

from backend.app.core.auth import provision
from backend.app.core.db import connect_admin

if __name__ == "__main__":
    if len(sys.argv) < 2 or not sys.stdin.isatty():
        raise SystemExit(
            "Use an interactive terminal: python provision.py Mira [other names]"
        )
    warnings.simplefilter("error", getpass.GetPassWarning)
    for name in sys.argv[1:]:
        password = getpass.getpass(
            f"New local password for {name} (12–256 characters): "
        )
        if password != getpass.getpass("Confirm: "):
            raise SystemExit("Passwords differ")
        with connect_admin() as c:
            provision(c, name, password)
        del password
        print(f"Provisioned {name}. Prior sessions revoked.")
