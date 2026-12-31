"""Check a compact view, stale snapshot and repaired draft in a read-only project."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run, RUNTIME
from experiments.stage72 import require


def check(exe, static):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        shutil.copytree("experiments/stage124/ports", work / "design")
        for name in ("review.json", "wiring.json", "activity.jsonl", "adjustments.jsonl", "add.xum"):
            shutil.copy(Path("experiments/stage156") / name, work)
        run = isolated_run(work, exe, runtime=() if static else RUNTIME)
        top = "design/xumi.toml"
        args = ["assist", top, "--review", "review.json", "--compact"]
        base = run(*args, "--limit", "1")
        (work / "base.json").write_bytes(base)
        start = json.loads(base)
        clipped = start["review"]["context"]
        first = clipped["first"]
        require(clipped["truncated"] and
                (first["signal"], first["index"], first["phase"], first["expected"],
                 first["actual"], first["bits"]) == ("left", 2, "after", 0, 127, "0x7f"), clipped)

        args.extend(["--baseline", "base.json"])
        later = work / "activity.jsonl"
        text = later.read_bytes()
        later.write_bytes(text + b"\n")
        require(json.loads(run(*args, status=2))["diagnostic"]["code"] == "E_STALE", "changed input")
        later.write_bytes(text)
        expanded = json.loads(run(*args, "--history", "4"))["review"]["context"]
        require(first == expanded["first"] and not expanded["truncated"] and
                expanded["signals"]["readout.a.sample"]["data"] == ["readout.a.din"], expanded)

        # Reuse the CLI snapshot in V1, including the editor's in-memory draft.
        query = dict(version=1, top=top, review=dict(plan="review.json", baseline=start["snapshot"],
                                                   compact=True, history=4))
        draft = dict(query, review=dict(query["review"], full=True),
                     overlays={"/project/design/sample_stage.xum": (work / "add.xum").read_text()})
        data = "".join(json.dumps(q) + "\n" for q in (query, draft, query))
        resumed, fixed, undone = map(json.loads, run("--session-v1", data=data.encode()).splitlines())
        require(resumed["review"]["context"] == undone["review"]["context"] == expanded, "undo")
        checked = fixed["review"]
        require(checked["status"] == "checked" and checked["context"]["first"] is None and
                checked["selection"]["scope"] == "full" and checked["wiring"]["checked"] == 2 and
                checked["budget"]["violations"] == [] and
                checked["diff"]["changes"][0]["paths"] == ["readout.a.sample", "readout.b.sample"],
                checked)
        print(json.dumps(dict(first=first, stale=True, fixed=checked["status"], restored=True)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static-orc", action="store_true")
    args = parser.parse_args()
    check(args.compiler.resolve(strict=True), args.static_orc)
