"""Switch the public contract, invalidate a single child and recover in V1."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.conv.edits.session import session
from experiments.interconnect.edits import normalized
from experiments.rtl_map.audit import require
from experiments.stage5.runner import edit
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage7a.runner import invoke, success
from experiments.stage7d.check_session import request
from experiments.stage93.increment.replay import ALL
from experiments.stage97.components.state.traffic import dispatch
from .__main__ import HERE, STD, build


def replay(compiler, work, root):
    family = "std" if (root / "std/flow.xdl").is_file() else "trial"
    roots = ["lib"] if family == "std" else ["lib", str(STD)]
    copytree(root, work / "lib")
    initial, _ = dispatch(8, 5)
    cmd = build(work, compiler, family, initial)
    main = work / cmd[1]
    text = main.read_text()
    report = {}
    with session(work, compiler, errors=True) as hot:
        def change(name, width=8, code=None, omit=False):
            case, _ = dispatch(width, 5)
            (work / "vectors.jsonl").write_text(vectors_text(case))
            msg = dict(version=1, top=main.name, params=case.params, emit=ALL,
                       library_roots=[] if omit else roots, sim="vectors.jsonl")
            with session(work, compiler, errors=bool(code)) as cold:
                expected = request(cold, msg)
            got = request(hot, msg)
            require(normalized(got) == normalized(expected), name)
            if code:
                require(not got["ok"] and got["diagnostic"]["code"] == code and
                        "artifacts" not in got, got.get("diagnostic", name))
                report[name] = dict(code=code, at=got["diagnostic"]["primary"])
                return
            require(got["ok"] and set(got["artifacts"]) == set(ALL), name)
            verify_trace(case, "\n".join(map(json.dumps, got["trace"])))
            notes = [item["code"] for item in got.get("notices", [])]
            require(notes == (["N_UNVERIFIED_PARAMS"] * 3 if width != 8 else []), notes)
            report[name] = dict(rebuilt=got["rebuilt"], reused=got["reused"], notes=notes)
            return got["artifacts"]

        first = change("initial")
        require(change("steady") == first and not report["steady"]["rebuilt"], "non-reuse")
        old_map = work / "old.json"
        old_map.write_text(json.dumps(first["netmap"]))
        for module, left, right, params in (
            ("join", "valid & ready_out", "ready_out & valid", "$A$9$B$5"),
            ("merge", "valid_a | valid_b", "valid_b | valid_a", "$W$8"),
        ):
            leaf = work / "lib" / family / f"{module}.xdl"
            original = leaf.read_text()
            leaf.write_text(edit(original, left, right))
            change(module)
            require(set(report[module]["rebuilt"]) == {"dispatch", f"{family}$flow$${module}" + params},
                    report[module])
            stale = invoke(work, cmd, "--verify-map", old_map)
            require(stale.returncode == 1 and "E_STALE_MAP" in stale.stderr, stale.stderr)
            leaf.write_text(original)
            require(change("undo_" + module) == first, module)
            success(invoke(work, cmd, "--verify-map", old_map))
        change("unverified", width=7)
        main.write_text(edit(text, "W = W]", "W = W + 1]"))
        change("width_mismatch", code="E_TYPE")
        main.write_text(edit(text, "A = W + 1", "A = 0"))
        change("zero", code="E_PARAM")
        main.write_text(text)
        change("missing", code="E_IMPORT", omit=True)
        require(change("restored") == first, "not restored")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--library-root", type=Path, default=HERE / "lib")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        print(json.dumps(replay(args.compiler.resolve(strict=True), Path(tmp),
                                args.library_root.resolve(strict=True)), indent=2))
