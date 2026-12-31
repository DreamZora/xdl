"""Replay the independent answers, including transfer markers and synthesized hardware."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import require
from experiments.stage92.delay import Case
from experiments.stage92.delay.__main__ import hardware
from ..__main__ import LIBRARY, ROOT, events
from .check import HERE, evaluate, rows


def audit(exe, library):
    result = evaluate(exe, library)
    trace, _ = rows()
    inputs = dict(clk=1, rst=1, valid_in=1, data_in=8, ready_out=1)
    outputs = dict(ready_in=1, valid_out=1, data_out=8, hops=3, counts=4)
    for version in ("manual", "usinglib"):
        directory = HERE / version
        seconds = int((directory / "end").read_text()) - int((directory / "start").read_text())
        require(0 < seconds <= 600, version)
        source = (directory / "first.xum").read_text()
        require(source == (directory / "final.xum").read_text(), "unexpected repair")
        for draft in ("first", "final"):
            require((directory / f"{draft}.log").read_text() == "", (version, draft))
        attempts = result["attempts"]
        require(attempts[version + "/first"] == attempts[version + "/final"], version)
        modules = attempts[version + "/first"]["definitions"]
        if version == "manual":
            require(modules == ["conveyor"], modules)
        else:
            require(len(modules) == 6 and all(any(f"$${name}$" in m for m in modules)
                    for name in ("skid", "cut_ready", "fifo", "fifo_pair", "sync_fifo")), modules)
        case = Case(version, "conveyor", source, inputs, outputs, {}, events(trace, outputs), {})
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "conveyor.xum").write_text(source)
            cmd = [exe, "conveyor.xum", "--library-root", library]
            result[version] = dict(seconds=seconds, costs=hardware(work, cmd, case))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--library-root", type=Path, default=LIBRARY)
    args = parser.parse_args()
    print(json.dumps(audit(args.compiler.resolve(), args.library_root.resolve()),
                     indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
