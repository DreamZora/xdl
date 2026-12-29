"""Run the holdout in an empty namespace with only a static ORC executable."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from experiments.constant_math.hold.checks import trace
from experiments.iteration.standalone import isolated_run
from experiments.stage39c import require
from .oracle import workload

HERE = Path(__file__).resolve().parent


def check(work, exe):
    copytree(HERE.parent / "stage126/lib/trial", work / "trial")
    copytree(HERE.parents[1] / "stdlib/std", work / "std")
    copyfile(HERE.parent / "stage116/pipeline.xdl", work / "pipeline.xdl")
    copyfile(HERE.parent / "stage96/slot.xdl", work / "slot.xdl")
    run = isolated_run(work, exe, runtime=())
    for name in ("observatory", "initial", "upgrade"):
        case, _ = workload(name)
        (work / "rows.jsonl").write_text("".join(json.dumps(r)+"\n" for r in case.rows))
        for arm in ("bits", "typed"):
            folder = {"observatory": HERE / "observatory" / arm, "initial": HERE / "edit" / arm,
                      "upgrade": HERE / "answers" / arm / "1"}[name]
            for source in folder.glob("*.xdl"):
                copyfile(source, work / source.name)
            request = dict(version=1, top=case.top+".xdl", library_roots=["."], sim="rows.jsonl")
            if arm == "bits":
                request["libs"] = ["pipeline.xdl", "slot.xdl"]
            elif name == "observatory":
                request["libs"] = ["timestamp.xdl"]
                pin = work / "timestamp.xdl"
                good = pin.read_text()
                pin.write_text(good.replace("orbit: uint[7], phase: uint[2]", "phase: uint[2], orbit: uint[7]"))
                run(request["top"], "--lib", pin.name, "--library-root", ".", "--emit", "sv", error="E_TYPE")
                pin.write_text(good)

            for engine in ("orc", "interpreter"):
                denied = name == "observatory" and arm == "bits" and engine == "orc"
                data = json.dumps(request | dict(engine=engine)).encode() + b"\n"
                reply = json.loads(run("--session-v1", data=data, status=int(denied)))
                if denied:
                    error = reply["diagnostic"]
                    require(error["code"] == "E_TARGET" and error["instance"] == "observatory.line.storage",
                            error)
                    print(name, arm, engine, error["code"])
                else:
                    expected = trace(case)
                    expected[-1]["engine"] = engine
                    require(reply["trace"] == expected, (name, arm, engine))
                    print(name, arm, engine, len(case.rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(Path(tmp), args.compiler.resolve(strict=True))
