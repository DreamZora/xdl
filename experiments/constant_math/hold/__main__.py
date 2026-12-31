"""Recheck the held-out measurement task and both frozen independent edits."""

import argparse
import json
from pathlib import Path

from experiments.stage39c import require
from .checks import measure, score, template


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    result = dict(measure=measure(compiler), template=template(compiler), edits=score(compiler))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    for arm in ("explicit", "direct"):
        require(result["edits"][arm][-1]["passed"], f"{arm} failed")
    require(result["edits"]["same_outputs"], "edit hardware differs")


if __name__ == "__main__":
    main()
