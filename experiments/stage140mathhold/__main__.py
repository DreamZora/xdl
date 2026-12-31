"""Check inventory and both parcel drafts against independent integer models."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.iteration.standalone import isolated_run
from experiments.stage7a.runner import check_ports
from experiments.stage13.hardware import logic
from experiments.stage78lang.replay import bench, call, require
from experiments.stage92.mask.clients import edit, pack
from experiments.stage92.mask.replay import FORMATS, simulate
from experiments.stage96.runner import equal
from experiments.stage107.__main__ import expected, write_rows
from experiments.stage125hold.__main__ import changes
from .oracle import CONFIGS, parcels, shelves, widths

HERE = Path(__file__).resolve().parent


def hardware(work, top, artifacts, inputs, outputs, rows):
    (work / "rows.txt").write_text("".join("".join(pack(row["inputs"], inputs)) + "\n" for row in rows))
    (work / "bench.v").write_text(bench(inputs, outputs, top, len(rows)))
    want = [pack(row["expect"], outputs) for row in rows]
    costs = {}
    for fmt, reader in FORMATS.items():
        source = "dut." + fmt
        (work / source).write_text(artifacts[fmt])
        call(work, "yosys", "-q", "-p",
             f"{reader} {source}; hierarchy -check -top {top}; proc; check -assert; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; scc -expect 0; check -assert; "
             "write_verilog -noattr mapped.v; write_json mapped.json")
        module = json.loads((work / "mapped.json").read_text())["modules"][top]
        check_ports(module, inputs, outputs)
        equal(list(module["ports"]), [*inputs, *outputs], top)
        costs[fmt] = logic(module)
        equal(costs[fmt]["flops"], 0, top)
        raw = source if fmt in ("sv", "v") else "raw.v"
        for dut in (raw, "mapped.v"):
            lines = simulate(work, dut, top)
            for i, (exp, got) in enumerate(zip(want, lines, strict=True), 1):
                equal(got.split(), exp, (top, fmt, dut, i))
    return costs


def session(run, requests, status=0):
    data = "".join(json.dumps(req) + "\n" for req in requests).encode()
    replies = run("--session-v1", data=data, status=status).splitlines()
    equal(len(replies), len(requests), "session replies")
    return [json.loads(line) for line in replies]


def faults(run, req, source, good, namespace):
    # Check both the diagnostic location and the first divergent observation.
    mutations = [
        ("shape", "sum_tree[N = N,", "sum_tree[N = N - 1,", ("E_TYPE", "shelf.batch", "selected")),
        ("width", "sat_add[W = B]", "sat_add[W = B - 1]", ("E_TYPE", "shelf.account", "base")),
        ("unbound", None, None, ("E_IMPORT", None, namespace + ".numeric")),
        ("selection", "bit_at(occupied, i)", "!bit_at(occupied, i)", (1, "increment", 0, 75)),
        ("base", "a = base", "a = 0", (2, "meter", 127, 0)),
        ("wrap", "meter = account.sum", "meter = base +% batch.total", (7, "meter", 127, 0)),
    ]
    report = {}
    for name, old, new, want in mutations:
        text = edit(source, old, new) if old else source
        bad = dict(req, overlays={"/project/shelf.xum": text}) if old else dict(req, library_roots=[])
        cold, = session(run, [bad], 1)
        first, hot, restored = session(run, [req, bad, req], 1)
        equal(hot["diagnostic"], cold["diagnostic"], name)
        for reply in (first, restored):
            for key in ("artifacts", "trace", "notices"):
                require(reply.get(key) == good.get(key), (name, key))
        err = hot["diagnostic"]
        loc = err["primary"]
        equal(loc["file"], "shelf.xum", name)
        token = text.splitlines()[loc["line"]-1][loc["column"]-1:loc["end_column"]-1]
        if err["event"]:
            equal(err["code"], "E_MISMATCH", name)
            event = {k: err["event"][k] for k in ("index", "signal", "expected", "actual")}
            equal(tuple(event.values()), want, name)
            report[name] = event
        else:
            equal((err["code"], err["instance"], token), want, name)
            report[name] = dict(code=err["code"], instance=err["instance"], token=token)
    return report


def control(top, source, namespace):
    # Keep the explicit chain to isolate saturation. On the parcel answer,
    # move cancellation back to the outputs without changing either component.
    if top == "shelf":
        plain = (HERE / "explicit/shelf.xum").read_text()
        prefix = f"import {namespace}.numeric\n" + plain.split("    let raw = ")[0]
        return prefix + """    inst add = numeric.sat_add[W = B](a = base, b = subtotal[N])
    drive increment = subtotal[N]
    drive meter = add.sum
    drive clipped = add.clipped
}
"""
    return source.split("    let zero:")[0] + """    inst a = numeric.sat_add[W = 7](a = prior, b = s.total)
    drive amount = s.total
    drive load = discard ? prior : a.sum
    drive over = discard ? 0 : a.clipped
}
"""


def check(work, exe, lib, namespace, folder, top, inputs, outputs, pairs, params):
    run = isolated_run(work, exe)
    filename = top + ".xum"
    path = work / filename
    source = (folder / filename).read_text()
    library = folder.name == "library" or folder.parent.name == "library"
    equal("import trial.numeric" in source, library, folder)
    if library:
        copytree(lib / namespace, work / namespace)
        source = edit(source, "import trial.numeric", "import " + namespace + ".numeric")
    path.write_text(source)
    rows = [dict(inputs=pins, expect=result) for pins, result in pairs]
    write_rows(work, rows, "in.jsonl")
    req = dict(version=1, top=filename, library_roots=["."] if library else [],
               emit=[*FORMATS, "netmap"], sim="in.jsonl", params=params)
    good, = session(run, [req])
    require(good["ok"] and good["trace"] == expected(rows), top)
    notices = good.get("notices", [])
    require(all(n["code"] == "N_UNVERIFIED_PARAMS" for n in notices), notices)
    result = dict(samples=len(rows), notices=[n["instance"] for n in notices])
    artifacts = good["artifacts"]
    paths = {top: top}
    if library:
        n, w = (params["N"], params["W"]) if params else (5, 4)
        tree, add = ("batch", "account") if top == "shelf" else ("s", "a")
        paths[f"{top}.{tree}"] = f"{namespace}$numeric$$sum_tree$N${n}$W${w}"
        paths[f"{top}.{add}"] = f"{namespace}$numeric$$sat_add$W${w + (n-1).bit_length()}"
    equal(artifacts["netmap"]["paths"], paths, top)
    if top == "parcel":
        starter = HERE / "edit"
        equal(set(file.name for file in folder.iterdir()), {filename}, "answer scope")
        original = (starter / filename).read_text()
        equal(source[source.index("module "):source.index("{")], original.split("{")[0], "parcel pins")
        result["edits"] = changes(starter, folder)
        broken, = session(run, [dict(req, overlays={"/project/parcel.xum": original})], 1)
        event = broken["diagnostic"]["event"]
        equal((event["index"], event["signal"], event["expected"], event["actual"]),
              (141, "amount", 15, 0), "unchanged starter")
    elif library and params == dict(N=5, W=4):
        result["faults"] = faults(run, req, source, good, namespace)
    if library and (top == "parcel" or params == dict(N=5, W=4)):
        path.write_text(control(top, source, namespace))
        alt, = session(run, [req])
        require(alt["ok"] and alt["trace"] == expected(rows), "cost control")
        result["control"] = hardware(work, top, alt["artifacts"], inputs, outputs, rows)
    result["costs"] = hardware(work, top, artifacts, inputs, outputs, rows)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    option = parser.add_mutually_exclusive_group()
    option.add_argument("--trial-root", type=Path, default=HERE.parent / "stage140math/lib")
    option.add_argument("--std-root", type=Path, help="exercise installed std.numeric instead")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    root = args.std_root or args.trial_root
    namespace = "std" if args.std_root else "trial"

    def replay(*case):
        with TemporaryDirectory() as tmp:
            return check(Path(tmp), compiler, root, namespace, *case)

    result = {}
    for n, w in CONFIGS:
        result[f"shelf-{n}x{w}"] = {
            arm: replay(HERE / arm, "shelf", *widths(n, w), shelves(n, w), dict(N=n, W=w))
            for arm in ("explicit", "library")}
    result["parcel"] = {
        arm: replay(submitted(HERE / "answers") / arm / "1", "parcel",
                    dict(parcels=20, usable=5, prior=7, discard=1),
                    dict(amount=7, load=7, over=1), parcels(), {})
        for arm in ("plain", "library")}
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
