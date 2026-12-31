"""Check adjacent lane identity through an edit, failure and restoration."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from ..stage72 import encode, require
from ..stage87counter.__main__ import child, exchange
from .cases import Workload


def adjacent(tool, root):
    task = Workload(root, "history")
    src = root / "history.xum"
    text = src.read_text()
    mask = "cat(slice(data, W - 1, 2), cat(bit_at(data, 0), bit_at(data, 1)))"
    edited = text.replace("bit_at(data, lane)", f"bit_at({mask}, lane)")
    require(text != edited, "missing data connection")
    request, _ = task.calls["interpreter"]["block"]
    with child(root, tool, 1) as proc:
        def replay():
            raw, _ = exchange(proc, request, False)
            return json.loads(raw)
        original = replay()
        require(original["ok"] and original["trace"][-1]["checked"] == 256, "original")
        src.write_text(edited)
        result = replay()
        diag = result["diagnostic"]
        event = diag["event"]
        require(result["ok"] is False and diag["code"] == "E_MISMATCH"
                and result["trace"] == original["trace"][:32] and event["index"] == 33
                and event["phase"] == "after" and event["signal"] == "delayed"
                and event["actual"] == 2 and event["expected"] == 1, f"adjacent lanes: {diag}")
        src.write_text(text)
        restored = replay()
        require(restored["ok"] and restored["trace"] == original["trace"], "restore")
    return dict(diagnostic=diag, prefix=len(result["trace"]), restored=restored["trace"][-1])


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        result = adjacent(Path(sys.argv[1]).resolve(), Path(directory) / "trial")
        sys.stdout.buffer.write(encode(result))
