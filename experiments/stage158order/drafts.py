"""Replay the 12 archived edits without changing a single submitted line."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage78lang import require
from experiments.stage156hold.checks import score
from experiments.stage156hold.oracle import HERE

ARCHIVE = HERE.parents[1] / "docs/measurements/ai-edits"


def replay(exe, draft, orc):
    src = HERE / "press"
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        top = (src / "press.xdl").read_text().splitlines(keepends=True)
        top[8] = draft["right"]
        (work / "press.xdl").write_text("".join(top))
        (work / "press_lane.xdl").write_text(draft["lane"])
        command = [exe, "press.xdl", "--lib", "press_lane.xdl", "--lib", src / "sample_delay.xdl",
                   "--sim", src / "public.jsonl"]
        result = subprocess.run(command, cwd=work, capture_output=True, text=True, timeout=30)
        if result.returncode:
            require("E_SYNTAX:" in result.stderr, result.stderr)
            return {"syntax": result.stderr.strip()}
        require(json.loads(result.stdout.splitlines()[-1])["checked"] == 6, result.stdout)
        scores = score(exe, "press", work, mapped=False, orc=orc)
        witness = ARCHIVE / "guard/press/witness.jsonl"
        last = subprocess.check_output(command[:-1] + [witness], cwd=work, timeout=30)
        require(json.loads(last.splitlines()[-1])["checked"] == 4, last)
        return {"pass": {k: sum(s["registers"].values()) for k, s in scores.items()}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--orc", action="store_true")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    for line in (ARCHIVE / "drafts/first.jsonl").read_text().splitlines():
        draft = json.loads(line)
        print(json.dumps({"n": draft["n"], **replay(exe, draft, args.orc)}))
