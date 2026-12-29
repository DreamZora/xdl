"""Force a reused specialization to exceed the cumulative budget in source order."""
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage7d.check_session import request
from experiments.stage7d.long_session import apply
from experiments.stage78lang import require
from experiments.stage87counter.__main__ import child
from experiments.stage93.increment.replay import check_trace, inputs
from . import HERE, TOP, LEAF, vectors


def project(first, count, heavy, shift=0):
    top = (HERE / TOP).read_text().replace("i - 4 * $floor_div(i,4)",
                                          f"i - {count} * $floor_div(i,{count})")
    top = "// shift caller\n" * shift + top
    leaf = (HERE / "derived" / LEAF).read_text()
    if heavy:
        functions = ["const fn twice0(n: pos) -> pos { return n }"]
        for power in range(1, 20):
            call = f"twice{power-1}(n)"
            functions.append(f"const fn twice{power}(n: pos) -> pos {{ return {call} + {call} }}")
        leaf = leaf.replace("groups(N)", "groups(twice19(N) / 524288)")
        leaf = leaf.replace("const fn groups", "\n    ".join(functions)+"\n    const fn groups")
    return dict(name=f"{first}_{count}", files={TOP: top, LEAF: leaf}, params={"N": first},
                rows=vectors(first, "up", count), top=TOP, children=64,
                emit=["signature", "sv", "v", "rtlil", "gates"])


def query(folder, proc, step):
    files, msg = inputs(step, step["emit"])
    msg["no_source_comments"] = True
    apply(folder, {}, files)
    return request(proc, msg)


def cold(work, compiler, step, fail=False):
    with child(work, compiler, int(fail)) as proc:
        return query(work, proc, step)


def boundary(compiler):
    """An extra logical definition can fail even when all old subtrees fit individually."""
    valid = project(2, 21, True)
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        plain = cold(folder, compiler, project(2, 21, False))
        check_trace(valid, plain)
        controls = {}
        for first in (1, 5):
            control = project(first, 22, False)
            reply = cold(folder, compiler, control)
            check_trace(control, reply)
            controls[first] = len(reply["rebuilt"])
            require(controls[first] == 23, "size control must compile 22 distinct leaves")
        faults = []
        with child(folder, compiler, 1) as proc:
            initial = query(folder, proc, valid)
            check_trace(valid, initial)
            require(plain["artifacts"] == initial["artifacts"], "identity changed hardware")
            require(len(initial["rebuilt"]) == 22 and not initial["reused"], "bad definition count")
            for first, shift in ((1, 0), (5, 1)):
                bad = project(first, 22, True, shift)
                live = query(folder, proc, bad)
                require(live == cold(folder, compiler, bad, fail=True), "wrong overflow after reuse")
                require(not live["ok"] and "trace" not in live and "artifacts" not in live, live.keys())
                diag = live["diagnostic"]
                require(diag["code"] == "E_LIMIT" and "project" in diag["message"], diag)
                require(diag["primary"] == dict(file=LEAF, line=1, column=8, end_column=12), diag)
                require(diag["secondary"] == dict(file=TOP, line=8+shift, column=18, end_column=22), diag)
                require("array.unit$gen$21" in diag["message"], diag)
                faults.append(diag)
            restored = query(folder, proc, valid)
            require(restored["plan_reused"] and not restored["rebuilt"] and
                    restored["artifacts"] == initial["artifacts"] and restored["trace"] == initial["trace"],
                    "rollback failed after cumulative limit")
        return dict(distinct_leaves=21, control_definitions=list(controls.values()), faults=faults)


def check_boundary(compiler):
    result = boundary(compiler)
    for diag, n in zip(result["faults"], (22, 26), strict=True):
        require(diag["instance"] == "array.unit$gen$21" and diag["params"] == {"N": n}, diag)
    return result
