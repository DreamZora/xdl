"""Record the unmodified declaration on its first compile, including a failed first attempt."""
import argparse
import json
from pathlib import Path
import subprocess

from experiments.stage57sta.reference import digest, require
from . import DESIGN, PROJECT


def observe(compiler):
    command = [compiler, *PROJECT, "--timing", DESIGN/"resets.xdlt", "--emit", "timing"]
    row = subprocess.run(command, capture_output=True, text=True, timeout=30)
    record = dict(compiler=digest(compiler), args=[str(i) for i in command[1:]], status=row.returncode,
                  stderr=row.stderr, output=json.loads(row.stdout) if row.returncode == 0 else row.stdout)
    return record


def check(record):
    require(record["status"] == 0 and not record["stderr"], record["stderr"])
    timing = record["output"]
    require(not timing["unconstrained_io"] and not timing["unconstrained_clocks"]
            and timing["sta"] == "not_run", "incomplete L0")
    budgets = {entry["port"]: entry for entry in timing["io_budgets"] if entry.get("reset")}
    require(set(budgets) == {"blank", "clear_n"}, budgets)
    for name, clk, low, high, line, polarity, count in (("clear_n", "sense", "-1/40", "3/8", 2, False, 1),
                                                       ("blank", "display", "1/8", "1/4", 3, True, 2)):
        item = budgets[name]
        require((item["clock"], item["edge"], item["min_ns"], item["max_ns"]) == (clk, "rising", low, high),
                item)
        require(item["active_high"] is polarity and item["register_bits"] == count
                and item["clocked_memories"] == 0, item)
        origin, = item["sources"]
        require((origin["file"], origin["line"], origin["column"]) == (str(DESIGN/"resets.xdlt"), line, 5), origin)
    return budgets


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    with args.out.open("x") as out:
        record = observe(args.compiler)
        out.write(json.dumps(record, indent=2, sort_keys=True)+"\n")
    print(check(record))


if __name__ == "__main__":
    main()
