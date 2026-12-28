"""Run only this benchmark family in a new Linux core scheduling group."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

from ..stage74 import digest
from ..stage78perf import sample
from ..stage79a.__main__ import deliver, measure, prepare
from ..stage82delivery import issues, read, reference, require, table
from . import LIMIT, private_group


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("preview", "candidate", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    args = cli.parse_args()
    a, b = args.preview.resolve(strict=True), args.candidate.resolve(strict=True)
    ref = reference()
    require([digest(a), digest(b)] == ref["binaries"], "changed programs")
    for i in range(1, LIMIT+1):
        folder = args.out/f"run{i}"
        if not folder.exists():
            while True:
                status = sample()
                if not status["processes"] and not status["unreadable"] and status["load1"] < 4:
                    break
                print("waiting", status, flush=True)
                sleep(5)
            audit = private_group()
            folder.mkdir(parents=True)
            with TemporaryDirectory() as tmp:
                data = prepare(Path(tmp), a)
                for name, item in data.items():
                    for exe in (a, b):
                        deliver(item, name, exe, True)
                for j in (1, 2):
                    row = measure(data, dict(A=a, B=b, R=a), audit=audit)
                    row.update(cases={k: v[2] for k, v in data.items()}, start=status,
                               binaries=[digest(a), digest(b)], core_scheduling=True)
                    (folder/f"{j}.json").write_text(json.dumps(row, sort_keys=True)+"\n")
                    table(row)
                    print(i, j, issues(row), flush=True)
        pair = [read(folder/f"{j}.json") for j in (1, 2)]
        for row in pair:
            table(row)
            require(row["core_scheduling"], "not isolated")
        if not any(issues(row) for row in pair):
            require(pair[0]["policy"] == pair[1]["policy"], "different policy")
            return
    raise SystemExit("no isolated pair met all criteria")


if __name__ == "__main__":
    main()
