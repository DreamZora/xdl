"""Replay the same six locked projects on RC2 and a directly modified library."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import digest, encoded
from ....stage76 import inventory
from ....stage78lang.replay import fingerprint
from ....stage76.__main__ import identify
from ....stage80second import cases
from ... import BASE, ORIGINAL, prepare_snapshot
from .. import ARMS, second_input
from . import exercise, expected_lock


def run(exe, jobs):
    kit = json.loads(second_input("locks/results.json"))["kits"]["rc2"]
    require(digest(exe) == kit["compiler"] and identify(exe, "1.0.0-rc.2", False) == kit
            and {k: v for k, v in inventory(exe.parent/"stdlib").items() if k.endswith(".xdl")} == BASE, "wrong kit")
    with TemporaryDirectory() as tmp:
        direct = Path(tmp)/"direct"
        files = prepare_snapshot(ORIGINAL, direct)

        def check(entry):
            case, arm = entry
            with TemporaryDirectory() as folder:
                work = Path(folder)/"project"
                work.mkdir()
                return case.name+"/"+arm, exercise(work, exe, case, arm, direct)

        matrix = [(case, arm) for case, _ in cases() for arm in ARMS]
        with ThreadPoolExecutor(jobs) as pool:
            results = dict(pool.map(check, matrix))
        require(inventory(direct) == files and identify(exe, "1.0.0-rc.2", False) == kit, "changed sources")
        return dict(compiler=kit["compiler"], library=fingerprint(files),
                    lock=json.loads(expected_lock(direct)), projects=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    print(encoded(run(args.compiler.resolve(strict=True), args.jobs)).decode(), end="")
