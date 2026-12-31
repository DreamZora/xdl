"""Inject legal but wrong wiring into a temporary copy; verify recovery."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from ...stage97.components import compile_xumi
from .__main__ import GENERATED, HERE, answers, require, word


def probe(work, exe):
    top = "lane_audit.xum"
    source = (HERE / top).read_text()
    vectors = [dict(inputs=dict(lanes=x), expect=answers(word(x, 5))) for x in range(32)]
    (work / "test.jsonl").write_text("".join(json.dumps(row) + "\n" for row in vectors))
    args = [exe, top, "--library-root", GENERATED, "--sim", "test.jsonl"]
    for pin, original, broken, sample in (
        ("active", "total.count", "0", 2),
        ("trailing", "edges.trailing", "edges.leading", 2),
        ("single", "pick.valid", "lanes != 0", 4),
    ):
        original = f"drive {pin} = {original}"
        require(source.count(original) == 1, pin)
        (work / top).write_text(source.replace(original, f"drive {pin} = {broken}"))
        first = f"E_MISMATCH: sample {sample} phase=after signal={pin}"
        print(compile_xumi(work, *args, error=first).strip())
        (work / top).write_text(source)
        result = json.loads(compile_xumi(work, *args).splitlines()[-1])
        require(result["checked"] == len(vectors), result)
    compile_xumi(work, exe, top, "--emit", "sv", error="E_IMPORT")
    print("3 restorations passed; omitted root rejected")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        probe(Path(tmp), Path(sys.argv[1]).resolve(strict=True))
