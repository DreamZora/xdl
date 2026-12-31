"""Compare an explicit circuit, a one-component edit and the complete numeric migration."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage7a.runner import check_ports
from experiments.stage13.hardware import logic
from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import FORMATS, simulate
from experiments.stage96.runner import EMIT, session
from experiments.stage107.__main__ import expected, write_rows
from .workload import addition, quota, reduction, sensor

HERE = Path(__file__).resolve().parent
TREES = [(1, 1), (2, 3), (3, 4), (4, 1), (5, 7), (9, 8), (3, 65), (6, 2)]
ADDS = [*range(1, 9), 17, 64, 65, 129, 9]


def hardware(work, top, art, inputs, outputs, rows, fault=None):
    (work / "bench.v").write_text(testbench(inputs, outputs, top, rows))
    (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], inputs))+"\n" for r in rows))
    samples = [(i, phase, pack(row[name], outputs)) for i, row in enumerate(rows, 1)
               for name, phase in (("before", "before"), ("expect", "after")) if name in row]
    costs = {}
    for fmt, read in FORMATS.items():
        src = "dut." + fmt
        (work / src).write_text(art[fmt])
        call(work, "yosys", "-qp", f"{read} {src}; hierarchy -check -top {top}; "
             "proc; check -assert; write_json raw.json; write_verilog -noattr raw.v; "
             "synth -flatten -noabc; scc -expect 0; check -assert; write_json net.json; "
             "write_verilog -noattr net.v")
        for stage in ("raw", "net"):
            module = json.loads((work / (stage+".json")).read_text())["modules"][top]
            check_ports(module, inputs, outputs)
            if stage == "raw":
                require(list(module["ports"]) == [*inputs, *outputs], (fmt, list(module["ports"])))
            else:
                costs[fmt] = logic(module)
            dut = src if stage == "raw" and fmt in ("sv", "v") else stage+".v"
            first = None
            for actual, (i, phase, want) in zip(simulate(work, dut, top), samples, strict=True):
                pins = actual.split()
                require(len(pins) == len(outputs), actual)
                if first is None and pins != want:
                    name, good, bad = next((k, a, b) for k, a, b in zip(outputs, want, pins) if a != b)
                    first = (i, phase, name, int(good, 2), int(bad, 2))
            require(first == fault, (top, stage, fmt, first, fault))
    return costs


def faults(work, exe, src, request, good, config):
    top = Path(request["top"]).stem
    file = str(work / request["top"])
    tests = {"zero_width": (dict(params=dict(W=0)), "E_PARAM")}

    def edit(old, new):
        require(src.count(old) == 1, (top, old))
        return dict(overlays={file: src.replace(old, new)})

    if top == "sum_tree":
        tests["empty"] = dict(params=dict(N=0)), "E_PARAM"
    if top == "calibrate":
        tests.update(raw=(edit("samples: Terms", "samples: uint[3 * W]"), "E_TYPE"),
                     shape=(edit("Terms[3]: uint[W]", "Terms[2]: uint[W + 2]"), "E_TYPE"),
                     signed=(edit("bias: uint", "bias: sint"), "E_TYPE"),
                     width=(edit("W = T", "W = W"), "E_TYPE"),
                     wrong_bias=(edit("b = bias", "b = tree.total"), "E_MISMATCH"))
        witness = (2, "after", "clipped", 0, 1)
    if top == "quota":
        tests.update(missing=(dict(library_roots=[]), "E_IMPORT"),
                     wrong_grant=(edit("bit_at(grants, i)", "bit_at(grants, 0)"), "E_MISMATCH"))
        witness = (7, "before", "offered", 12, 15)
    errors = {}
    for kind, (change, code) in tests.items():
        bad = dict(request, **change)
        _, fail, undo = session(work, exe, [request, bad, request])
        cold, = session(work, exe, [bad])
        require(undo["artifacts"] == good["artifacts"] and undo["trace"] == good["trace"], kind)
        diag = fail["diagnostic"]
        require(diag == cold["diagnostic"] and diag["code"] == code, diag)
        if code == "E_MISMATCH":
            event = diag["event"]
            require(tuple(event[k] for k in ("index", "phase", "signal", "expected", "actual"))
                    == witness, event)
            build, = session(work, exe, [{k: v for k, v in bad.items() if k != "sim"}])
            hardware(work, top, build["artifacts"], *config, fault=witness)
            errors[kind] = dict(code=code, first=witness)
        else:
            pos = diag["primary"]
            require(pos["file"] == request["top"] and pos["column"] < pos["end_column"], diag)
            if code == "E_IMPORT":
                require(pos == dict(file=request["top"], line=1, column=8,
                                    end_column=len(src.splitlines()[0])+1), diag)
            if code == "E_TYPE":
                require(diag["instance"].startswith("calibrate.") and diag["secondary"], diag)
            errors[kind] = dict(code=code, at=pos)
    return errors


def run(work, exe, root, key, path, cases, check_errors=False):
    top = path.stem
    src = path.read_text().replace("trial.numeric", key + ".numeric")
    (work / path.name).write_text(src)
    requests = []
    for i, (params, (_, _, rows)) in enumerate(cases):
        name = f"input{i}.jsonl"
        write_rows(work, rows, name)
        requests.append(dict(version=1, top=path.name, library_roots=[str(root)], emit=EMIT,
                             params=params, sim=name))
    replies = session(work, exe, [*requests, requests[0], requests[0]])
    report = {}
    for i, ((params, config), reply) in enumerate(zip(cases, replies[:-2], strict=True)):
        require(reply["ok"], (path.name, params, reply.get("diagnostic")))
        cold, = session(work, exe, [requests[i]])
        require(reply["trace"] == cold["trace"] == expected(config[2]), (top, params))
        require(reply["artifacts"] == cold["artifacts"], (top, params, "stale artifacts"))
        notices = reply.get("notices", [])
        if top in ("sum_tree", "sat_add"):
            require([item["code"] for item in notices] ==
                    (["N_UNVERIFIED_PARAMS"] if i == len(cases)-1 else []), notices)
        cost = hardware(work, top, reply["artifacts"], *config)
        bits = {"quota": config[1].get("used", 0)+1, "calibrate": config[1].get("reading", 0)+2}
        require(all(c["flops"] == bits.get(top, 0) for c in cost.values()), (top, params, cost))
        report[",".join(map(str, params.values()))] = dict(
            samples=len(config[2]), costs=cost, notices=[item["instance"] for item in notices])
    for undo in replies[-2:]:
        require(undo["artifacts"] == replies[0]["artifacts"] and
                undo["trace"] == replies[0]["trace"], (top, "restore"))
    require(replies[-1]["plan_reused"] and not replies[-1]["rebuilt"], top)
    if check_errors:
        report["errors"] = faults(work, exe, src, requests[0], replies[0], cases[0][1])
    return report


def verify(work, exe, root, key):
    short = list(map(json.loads, (HERE / "short.jsonl").read_text().splitlines()))
    require(short == quota(3, 4)[2][:8], "changed short trace")
    result = {}
    for name, cases in (
        ("sum_tree", [(dict(N=n, W=w), reduction(n, w)) for n, w in TREES]),
        ("sat_add", [(dict(W=w), addition(w)) for w in ADDS]),
    ):
        result[name] = run(work, exe, root, key, root / key / (name+".xum"), cases, True)
    for top, folders, cases in (
        ("quota", ["manual", "partial", ""],
         [(dict(N=n, W=w), quota(n, w)) for n, w in [(3, 4), (1, 1), (5, 7), (9, 8)]]),
        ("calibrate", ["sensors/plain", "sensors/tree", "sensors"],
         [(dict(W=w), sensor(w)) for w in [4, 1, 65]]),
    ):
        result[top] = {label: run(work, exe, root, key, HERE / folder / (top+".xum"),
                                  cases, label == "both")
                       for label, folder in zip(("manual", "one", "both"), folders, strict=True)}
    return result


def isolated(work, exe, root, key, static_orc):
    copytree(root / key, work / key)
    call = isolated_run(work, exe, runtime=() if static_orc else RUNTIME)
    for path, rows in ((HERE / "quota.xum", quota(3, 4)[2]), (HERE / "sensors/calibrate.xum", sensor(4)[2])):
        (work / path.name).write_text(path.read_text().replace("trial.numeric", key + ".numeric"))
        write_rows(work, rows, "inputs.jsonl")
        cmd = (path.name, "--library-root", ".")
        call(path.name, "--emit", "sv", error="E_IMPORT")
        call(*cmd, "-P", "W=0", error="E_PARAM")
        for fmt in FORMATS:
            output = call(*cmd, "--emit", fmt)
            require(b"sum_tree" in output and b"sat_add" in output, (path, fmt))
        for engine in (("interpreter", "orc") if static_orc else ("interpreter",)):
            trace = call(*cmd, "--engine", engine, "--sim", "inputs.jsonl")
            want = expected(rows)
            want[-1]["engine"] = engine
            require(list(map(json.loads, trace.splitlines())) == want, (path, engine))
            print(path.stem, want[-1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--library-root", type=Path, default=HERE / "lib")
    parser.add_argument("--isolated", action="store_true")
    parser.add_argument("--static-orc", action="store_true")
    args = parser.parse_args()
    root = args.library_root.resolve(strict=True)
    exe = args.compiler.resolve(strict=True)
    key = "std" if (root / "std/numeric.xum").is_file() else "trial"
    with TemporaryDirectory() as tmp:
        if args.isolated or args.static_orc:
            isolated(Path(tmp), exe, root, key, args.static_orc)
        else:
            print(json.dumps(verify(Path(tmp), exe, root, key), indent=2))
