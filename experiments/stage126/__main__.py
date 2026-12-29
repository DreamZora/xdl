"""Public dispatch: compare legacy pins and generic handshakes with independent queues."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import require
from experiments.stage96.runner import EMIT, session
from experiments.stage107.__main__ import expected, write_rows
from .dispatch.traffic import workload
from .replay import hardware

HERE = Path(__file__).resolve().parent
STD = HERE.parents[1] / "stdlib"
ORDER = ("clk rst stop service_data service_valid service_ready maintenance_data maintenance_valid "
         "maintenance_ready apply_data apply_valid apply_ready audit_data audit_valid audit_ready "
         "from_maintenance used").split()
CASES = [("default", 5, 3, 2), ("alarm", 5, 3, 2), ("single", 1, 1, 1),
         ("pair", 3, 2, 2), ("wide", 65, 5, 3)]


def inspect(art, typed, params, alarm):
    sig = art["signature"]
    layout = sig["inputs"]["service_data"]["layout"]
    fields = layout["fields"]
    require([f["name"] for f in fields] == (["alarm"] if alarm else []) + ["op", "tag", "delta"],
            fields)
    require(fields[-3]["layout"]["variants"] == ["Hold", "Arm", "Send"] and
            fields[-1]["type"] == f"sint[{params['W']}]", fields)
    for output in ("apply_data", "audit_data"):
        require(sig["outputs"][output].get("layout") == (layout if typed else None), output)
    defs = art["ir"]["definitions"]
    paths = art["netmap"]["paths"]
    stats = dict(definitions=len(defs), instances=len(paths) - 1)
    if typed:
        require(len(defs) == 8 and len(paths) == 7 + params["N"] + params["D"], stats)
        for name, unit in defs.items():
            if name != "dispatch":
                require(unit["type_parameters"]["T"] == layout, name)
            for pin, obj in unit["signals"].items():
                if pin.endswith(("_data", ".q")) or pin in ("held", "d", "q"):
                    require(obj["layout"] == layout, (name, pin, obj))
        stats["register_bits"] = sum(
            sig["width"] for definition in paths.values()
            for sig in defs[definition]["signals"].values() if sig["role"] == "register")
        bits = (params["D"] + params["N"] + 2) * layout["width"] + params["D"].bit_length()
        require(stats["register_bits"] == bits + params["N"] + 4, stats)
    return stats


def check_errors(work, exe, request, source, config, first):
    """Change only the caller and compare recovery with a clean build."""
    name = str(work / "dispatch.xdl")
    alien = source.replace("    interface Link", "    struct Other { value: uint[W + 5] }\n"
                                               "    interface Link")
    alien = alien.replace("stream.fifo[T = Job", "stream.fifo[T = Other")
    swap = source.replace("service -> select.a", "service -> select.b")
    swap = swap.replace("maintenance -> select.b", "maintenance -> select.a")
    scenarios = dict(layout=(dict(overlays={name: alien}), "E_TYPE"),
                     empty=(dict(params=dict(request["params"], D=0)), "E_PARAM"),
                     no_stage=(dict(params=dict(request["params"], N=0)), "E_PARAM"),
                     absent=(dict(library_roots=[]), "E_IMPORT"),
                     source=(dict(overlays={name: swap}), "E_MISMATCH"))
    report = {}
    for kind, (change, code) in scenarios.items():
        bad = dict(request, **change)
        build = {k: v for k, v in bad.items() if k != "sim"}
        _, built, failed, undo = session(work, exe, [request, build, bad, request])
        cold, = session(work, exe, [bad])
        require(undo["trace"] == first["trace"] and undo["artifacts"] == first["artifacts"], kind)
        diag = failed["diagnostic"]
        require(not cold["ok"] and diag == cold["diagnostic"] and diag["code"] == code, diag)
        if kind == "source":
            event = diag["event"]
            witness = (2, "before", "service_ready", 1, 0)
            require(tuple(event[k] for k in ("index", "phase", "signal", "expected", "actual"))
                    == witness, event)
            hardware(work, "dispatch", ORDER, built["artifacts"], *config[:3], fault=witness)
            report[kind] = dict(code=code, first=witness)
        else:
            require(not built["ok"] and built["diagnostic"] == diag, diag)
            report[kind] = dict(code=code, position=diag["primary"])
    return report


def project(work, exe, root, typed):
    src = HERE / "dispatch"
    if typed:
        key = "std" if (root / "std/stream.xdl").is_file() else "trial"
        text = (src / "dispatch.xdl").read_text().replace("trial.stream", key + ".stream")
        libs = []
    else:
        text = (src / "legacy/dispatch.xdl").read_text()
        libs = [str(HERE.parent / path) for path in ("stage116/pipeline.xdl", "stage96/slot.xdl")]
    top = work / "dispatch.xdl"
    top.write_text(text)
    requests, configs = [], []
    for name, w, d, n in CASES:
        alarm = name == "alarm"
        config = workload(w + 5 + alarm, d, n)
        if name == "default":
            public = list(map(json.loads, (src / "short.jsonl").read_text().splitlines()))
            require(public == config[2][:len(public)], "changed example")
        write_rows(work, config[2], name + ".jsonl")
        req = dict(version=1, top=top.name, library_roots=[str(root)], libs=libs, emit=EMIT,
                   params=dict(W=w, D=d, N=n), sim=name + ".jsonl")
        if alarm:
            req["overlays"] = {str(top): text.replace("struct Job { op:", "struct Job { alarm: bit, op:")}
        requests.append(req)
        configs.append(config)
    hot = session(work, exe, [*requests, requests[0], requests[0]])
    require(hot[-1]["ok"] and hot[-1]["plan_reused"] and not hot[-1]["rebuilt"],
            hot[-1].get("diagnostic"))
    report = {}
    for case, req, config, got in zip(CASES, requests, configs, hot[:-2], strict=True):
        name = case[0]
        cold, = session(work, exe, [req])
        require(got["ok"], got.get("diagnostic"))
        require(cold["artifacts"] == got["artifacts"] and cold["trace"] == got["trace"]
                == expected(config[2]), case)
        art = got["artifacts"]
        result = inspect(art, typed, req["params"], name == "alarm")
        costs = hardware(work, "dispatch", ORDER, art, *config[:3])
        if typed:
            require(all(cost["flops"] == result["register_bits"] for cost in costs.values()), costs)
        report[name] = dict(result, samples=len(config[2]), params=req["params"], costs=costs,
                            traffic=config[3], rebuilt=len(got["rebuilt"]), reused=len(got["reused"]))
    for undo in hot[-2:]:
        require(hot[0]["artifacts"] == undo["artifacts"] and hot[0]["trace"] == undo["trace"], "undo")
    if typed:
        report["errors"] = check_errors(work, exe, requests[0], text, configs[0], hot[0])
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--library-root", type=Path, default=HERE / "lib")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        legacy = project(Path(tmp), exe, STD, False)
        typed = project(Path(tmp), exe, args.library_root.resolve(strict=True), True)
    print(json.dumps(dict(legacy=legacy, typed=typed), indent=2))
