"""Switch Gray converter widths and recover from invalid specialization and missing roots."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage6a.oracle import _samples, vectors_text, verify_trace
from ...stage13.cases import Case
from ...stage78lang import require
from ...stage80select import unpack
from ...stage96.runner import session
from ...stage97.components import FORMATS, compile_xumi
from .__main__ import HERE, WIDTHS, command, convert, march, qam


def cases():
    for w in WIDTHS:
        inputs, outputs = dict(data_in=w, code_in=w), dict(code_out=w, data_out=w)
        rows = [(unpack(inputs, x), unpack(outputs, y)) for x, y in convert(w) if "x" not in x]
        yield Case("convert", {"W": w}, inputs, outputs, rows)
    yield from (qam(3), qam(4), march(5), march(8))


def run(work, exe, jit, lib, key):
    requests = []
    expected = []
    scores = {}
    for case in cases():
        cmd = command(work, exe, case.name, case.params["W"], lib, key)
        vectors = case.key + ".jsonl"
        (work / vectors).write_text(vectors_text(case))
        req = dict(version=1, top=cmd[1], params=case.params, sim=vectors,
                   library_roots=[str(lib)], emit=[*FORMATS, "netmap", "ir", "signature"])
        requests.extend([req, req, dict(req, params={"W": 0}), dict(req, library_roots=[]), req])
        expected.append(case)
        if jit:
            args = [jit, *cmd[1:], "--sim", vectors, "--engine", "orc"]
            if case.params["W"] > 128:
                compile_xumi(work, *args, error="E_TARGET: LLVM ORC supports values up to 128 bits")
                scores[case.key] = "E_TARGET"
            else:
                trace = compile_xumi(work, *args).splitlines()
                n = len(case.vectors)
                require(json.loads(trace.pop()) == dict(status="ok", engine="orc",
                                                         samples=n, checked=n), case.key)
                _samples(case, trace)
                scores[case.key] = n

    hot = session(work, exe, requests)
    for i, case in enumerate(expected):
        first, cached, bad, omitted, restored = hot[i*5:i*5+5]
        cold, = session(work, exe, [requests[i*5]])
        require(cold["ok"], cold.get("diagnostic"))
        verify_trace(case, "\n".join(map(json.dumps, cold["trace"])))
        for fault, code in ((bad, "E_PARAM"), (omitted, "E_IMPORT")):
            require(not fault["ok"] and fault["diagnostic"]["code"] == code, case.key)
        for item in (first, cached, restored):
            require(item["ok"], item.get("diagnostic"))
            require(item["artifacts"] == cold["artifacts"] and item["trace"] == cold["trace"],
                    (case.key, "stale result"))
        require(not cached["rebuilt"] and cached["plan_reused"], case.key)
    return dict(requests=len(requests), fresh=len(expected), orc=scores)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--jit", type=Path)
    parser.add_argument("--standard", type=Path, help="use an explicit std.coding root")
    args = parser.parse_args()
    lib, key = (args.standard.resolve(), "std") if args.standard else (HERE / "lib", "trial")
    with TemporaryDirectory() as temp:
        result = run(Path(temp), args.compiler.resolve(), args.jit.resolve() if args.jit else None,
                     lib, key)
        print(json.dumps(result, indent=2, sort_keys=True))
