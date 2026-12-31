"""Install pinned Xumi sources into vendor/ from a cache or an explicit Git fetch."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from . import vendor


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="vendor.toml next to xumi.toml")
    parser.add_argument("--cache", required=True, type=Path, help="local content cache")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", dest="action", action="store_const", const="offline",
                      help="require an existing lock and cached files (default)")
    mode.add_argument("--fetch", dest="action", action="store_const", const="fetch",
                      help="fetch from the declared Git sources and verify the current lock")
    mode.add_argument("--write-lock", dest="action", action="store_const", const="write-lock",
                      help="fetch explicit commits and create or update vendor.lock")
    parser.set_defaults(action="offline")
    parser.add_argument("--ca-file", type=Path, help="CA certificate bundle for HTTPS fetches")
    args = parser.parse_args()
    try:
        print(json.dumps(vendor(**vars(args)), sort_keys=True))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(json.dumps(dict(status="failed", code=getattr(error, "code", "E_VENDOR"),
                              message=str(error))), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
