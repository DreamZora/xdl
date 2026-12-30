"""Replay the first actual compiler failure from each rejected draft; keep blind scores intact."""
import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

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
DIAG = re.compile(r"Trial.xdl:(\d+):(\d+): (E_\w+): .*\(end column (\d+)\)")


def diagnostics(exe):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        box = sandbox(exe, work)
        caught = []
        for line in (ANSWERS / "attempts.jsonl").read_text().splitlines():
            record = json.loads(line)
            if record["lang"] != "xdl":
                continue
            for e in record["events"]:
                if e["action"] != "submit" or e["compiled"]:
                    continue
                draft = f'{record["id"]}/{e["number"]}'
                original = DIAG.search(e["public"]["error"]).groups()
                (work / "Trial.xdl").write_bytes((ANSWERS / draft / "Trial.xdl").read_bytes())
                current = call(work, *box, "Trial.xdl", "-P", "W=8", "-P", "MONITOR=true",
                               "--emit", "sv", fails=True)
                hint = "xdl explain invert" if "got ~" in current else HINTS[original[2]]
                require(DIAG.search(current).groups() == original and hint in current, (draft, current))
                caught.append(dict(draft=draft, diagnostic=current.strip()))
        require(len(caught) == 8, len(caught))
        for term in ("mux", "if"):
            source = call(work, *box, "explain", term)
            (work / "example.xdl").write_text(source)
            call(work, *box, "example.xdl", "--emit", "sv")
        return caught


def recheck(exe):
    paths = tools(exe, Path("target/stage94"))
    cases = json.loads((ANSWERS / "preflight.json").read_text())["tasks"]["rtl/add"]["cases"]
    start = (TASK / "start/Trial.xdl").read_bytes()
    outcomes = {}
    for source in sorted((HERE / "repairs").glob("*/*/Trial.xdl")):
        key = source.parent.relative_to(HERE / "repairs").as_posix()
        draft = source.read_bytes()
        require(changes(start, draft)["scope"], key)
        result = evaluate(paths, "xdl", draft, TASK, cases)
        outcomes[key] = {k: result[k] for k in ("compiled", "ok")}
    records = json.loads((HERE / "repairs/received.json").read_text())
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
