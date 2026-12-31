"""Route an ECP5 design or recompute the checked-in reduced evidence."""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .route import CASES, HERE, flow
from .review import summarize


def write(directory, data, seed=41):
    case = data["case"]
    summary = summarize(data, case, seed)
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    summary["evidence_sha256"] = sha256(raw).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    (directory/f"{case}.json.gz").write_bytes(gzip.compress(raw, mtime=0))
    (directory/f"{case}.json").write_text(json.dumps(summary, indent=2, sort_keys=True)+"\n")


def verify(directory, case, seed=41):
    raw = gzip.decompress((directory/f"{case}.json.gz").read_bytes())
    summary = summarize(json.loads(raw), case, seed)
    summary["evidence_sha256"] = sha256(raw).hexdigest()
    if summary != json.loads((directory/f"{case}.json").read_bytes()):
        raise ValueError("stale report or changed evidence")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--seed", choices=(41, 67), type=int, default=41)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--out", type=Path, default=Path("target/r8/board"))
    parser.add_argument("--check", type=Path, nargs="?", const=HERE)
    args = parser.parse_args()
    if args.seed != 41 and args.case != 'mcu':
        parser.error('--seed 67 requires --case mcu')
    for case in [args.case] if args.case else CASES:
        if not args.check:
            args.out.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix=f"work-{case}-", dir=args.out.resolve()) as tmp:
                write(args.out, flow(Path(tmp), case, args.compiler.resolve(strict=True), args.seed), args.seed)
        result = verify(args.check or args.out, case, args.seed)
        if result["before_reset_fix"]:
            print("Historical evidence only, before the reset fix")
        for pin, p in result["clocks"].items():
            print(f"{case} {pin} {p['clock_hz']} Hz, {p['registers']} FF, slack {p['slack_ps']:+} ps")


if __name__ == "__main__":
    main()
