"""Print a fresh reconstruction, or verify a committed RC2 summary."""
from argparse import ArgumentParser
import sys

from . import HERE, collect, encode, require

cli = ArgumentParser(description=__doc__)
cli.add_argument("--check", action="store_true")
args = cli.parse_args()
result = collect()
if args.check:
    require((HERE/"unified.json").read_bytes() == encode(result), "stale RC2 evidence")
    print("Verified", result["package"]["commit"], "with", len(result["reports"]), "evidence groups")
else:
    sys.stdout.buffer.write(encode(result))
