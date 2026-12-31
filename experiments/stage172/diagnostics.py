"""Replay the first actual compiler failure from each rejected draft; keep blind scores intact."""
import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.paired_hdl.contracts import changes
from experiments.paired_hdl.hardware import evaluate, tools
from experiments.stage78lang.replay import call, require
from experiments.stage141events.__main__ import sandbox

HERE = Path(__file__).resolve().parent
TASK = HERE / "suite/rtl/add"
ANSWERS = HERE / "answers"
HINTS = {
    "E_SYNTAX": "reg at the start of sync",
    "E_CALL": "sel ? a : b",
    "E_CONST": "use -%",
}
DIAG = re.compile(r"Trial\.xum:(\d+):(\d+): (E_\w+): .*\(end column (\d+)\)")


def diagnostics(exe):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        box = sandbox(exe, work)
        caught = []
        for line in (submitted(ANSWERS) / "attempts.jsonl").read_text().splitlines():
            record = json.loads(line)
            if record["lang"] != "xdl":
                continue
            for e in record["events"]:
                if e["action"] != "submit" or e["compiled"]:
                    continue
                draft = f'{record["id"]}/{e["number"]}'
                original = DIAG.search(e["public"]["error"].replace("Trial.xdl:", "Trial.xum:")).groups()
                (work / "Trial.xum").write_bytes((submitted(ANSWERS) / draft / "Trial.xum").read_bytes())
                current = call(work, *box, "Trial.xum", "-P", "W=8", "-P", "MONITOR=true",
                               "--emit", "sv", fails=True)
                hint = "xumi explain invert" if "got ~" in current else HINTS[original[2]]
                require(DIAG.search(current).groups() == original and hint in current, (draft, current))
                caught.append(dict(draft=draft, diagnostic=current.strip()))
        require(len(caught) == 8, len(caught))
        for term in ("mux", "if"):
            source = call(work, *box, "explain", term)
            (work / "example.xum").write_text(source)
            call(work, *box, "example.xum", "--emit", "sv")
        return caught


def recheck(exe):
    paths = tools(exe, Path("target/stage94"))
    cases = json.loads((submitted(ANSWERS) / "preflight.json").read_text())["tasks"]["rtl/add"]["cases"]
    start = (TASK / "start/Trial.xum").read_bytes()
    repairs = submitted(HERE / "repairs")
    outcomes = {}
    for source in sorted(repairs.glob("*/*/Trial.xum")):
        key = source.parent.relative_to(repairs).as_posix()
        draft = source.read_bytes()
        require(changes(start, draft)["scope"], key)
        result = evaluate(paths, "xumi", draft, TASK, cases)
        outcomes[key] = {k: result[k] for k in ("compiled", "ok")}
    records = json.loads((repairs / "received.json").read_text())
    expected = {row["draft"]: row["public"] and row["independent"] for row in records}
    require(len(records) == 4 and {k: v["ok"] for k, v in outcomes.items()} == expected,
            "changed repair inventory or verdict")
    return outcomes


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    cli.add_argument("--jit", type=Path, required=True)
    args = cli.parse_args()
    x = args.compiler.resolve(strict=True)
    messages = diagnostics(x)
    require(messages == diagnostics(args.jit.resolve(strict=True)), "diagnostics differ")
    print(json.dumps(dict(diagnostics=messages, repairs=recheck(x)), indent=2))
