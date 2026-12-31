"""Run the same receive-domain workload on the recovered hard RAM and its faults."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest
from ..stage66replay import stimulus
from . import CASES, HERE, audit, canonical, ledger
from .device import monitor, rebuild, simulate


def check(work, compiler):
    rows, original = stimulus()
    files = rebuild(work, compiler, rows)
    (work/"monitor.v").write_text(monitor())
    files["monitor.v"] = digest(work/"monitor.v")
    book, commands = ledger(rows)
    for name in CASES:
        trace = simulate(work, name)
        if name == "normal":
            baseline = "".join(line.rsplit(" ", 2)[0]+"\n" for line in trace.splitlines())
            require(baseline == (work/"trace.txt").read_text(), "monitor changed recovered behavior")
        book["runs"][name] = audit(rows, trace, commands, name, book["accepted"])
        files[name+".v"] = digest(work/(name+".v"))
    normal = book["runs"]["normal"]
    require(book["runs"]["repeat"]["outputs_sha256"] == normal["outputs_sha256"],
            "repeat should leave all outputs untouched")
    require(files["normal.v"] == files["compiled.v"], "nominal recovered circuit changed")
    (work/"ledger.json").write_bytes(canonical(book))
    summary = {}
    for name, run in book["runs"].items():
        details = dict(run)
        writes = details.pop("writes")
        summary[name] = dict(details, write_count=len(writes), writes_sha256=sha256(canonical(writes)).hexdigest())
    return dict(input_sha256=book["input_sha256"], accepted_sha256=sha256(canonical(book["accepted"])).hexdigest(),
                reference=original, ledger=digest(work/"ledger.json"), files=files, runs=summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    result = check(args.out, args.compiler)
    (args.out/"results.json").write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    if args.compare:
        require(result == json.loads((HERE/"results.json").read_bytes()), "different hard RAM evidence")
    for name, item in result["runs"].items():
        print(name, item["write_count"], "writes", item["first_write"], "first output", item["first_output"])


if __name__ == "__main__":
    main()
