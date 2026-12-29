"""Compare command dispatch across edits, including recovery and stale mappings."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.conv.edits.session import session
from experiments.interconnect.edits import normalized
from experiments.stage5.runner import edit
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage7a.runner import invoke, success
from experiments.stage7d.check_session import request
from experiments.stage78lang import require
from experiments.stage93.increment.replay import ALL
from experiments.stage97.components.state.traffic import dispatch

HERE = Path(__file__).resolve().parent


def replay(work, exe):
    copytree(HERE / "lib", work / "lib")
    copytree(HERE.parent / "stage97/components/lib", work / "aux")
    top = work / "dispatch.xdl"
    source = (HERE / top.name).read_text()
    top.write_text(source)
    leaf = work / "lib/trial/broadcast.xdl"
    original = leaf.read_text()
    record = {}
    with session(work, exe, errors=True) as hot:
        def pair(name, *, width=8, roots=("lib", "aux"), code=None):
            case, _ = dispatch(width, 5)
            (work / "run.jsonl").write_text(vectors_text(case))
            msg = dict(version=1, top=top.name, library_roots=list(roots), emit=ALL,
                       sim="run.jsonl", params=case.params)
            with session(work, exe, errors=bool(code)) as cold:
                want = request(cold, msg)
            got = request(hot, msg)
            require(normalized(got) == normalized(want), name)
            if code:
                diag = got["diagnostic"]
                require(not got["ok"] and diag["code"] == code and "artifacts" not in got, diag)
                record[name] = dict(code=code, at=diag["primary"])
                return
            require(got["ok"] and set(got["artifacts"]) == set(ALL), name)
            verify_trace(case, "\n".join(map(json.dumps, got["trace"])))
            notes = [item["code"] for item in got.get("notices", [])]
            require(notes == (["N_UNVERIFIED_PARAMS"] if width != 8 else []), name)
            record[name] = dict(rebuilt=got["rebuilt"], reused=got["reused"], notes=notes)
            return got["artifacts"]

        first = pair("initial")
        (work / "old.json").write_text(json.dumps(first["netmap"]))
        require(pair("steady") == first and record["steady"]["rebuilt"] == [], "no hot reuse")
        pair("missing", roots=("aux",), code="E_IMPORT")
        top.write_text(edit(source, "N = 2", "N = 0"))
        pair("illegal", code="E_PARAM")
        top.write_text(source)
        require(pair("recovered") == first, "error recovery")
        pair("other_width", width=9)
        require(pair("reset_width") == first, "width round trip")
        check = [exe, top.name, "--library-root", "lib", "--library-root", "aux",
                 "-P", "W=8", "-P", "P=5", "--verify-map", "old.json"]
        success(invoke(work, check))
        leaf.write_text(edit(original, "valid_in & ready", "ready & valid_in"))
        pair("edit_leaf")
        stale = invoke(work, check)
        require(stale.returncode == 1 and "E_STALE_MAP" in stale.stderr, stale.stderr)
        leaf.write_text(original)
        require(pair("undo_leaf") == first, "leaf round trip")
        success(invoke(work, check))
        for name in ("edit_leaf", "undo_leaf"):
            require(set(record[name]["rebuilt"]) == {"dispatch", "trial$flow$$broadcast$N$2$W$14"}
                    and len(record[name]["reused"]) == 2, record[name])
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    with TemporaryDirectory() as tmp:
        print(json.dumps(replay(Path(tmp), parser.parse_args().compiler.resolve(strict=True)), indent=2))
