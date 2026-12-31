"""Replay the shared terminal matcher in the isolated native engines and emitted hardware."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage78lang.replay import require
from experiments.stage107.__main__ import expected, write_rows
from experiments.stage140math.__main__ import hardware

from .oracle import workload
from .preflight import ARMS, HERE, ROOT, request, verify

FORMATS = ["v", "sv", "rtlil", "gates"]
MUTATIONS = {
    False: [
        ("source", "symbol = select.dst.data", "symbol = select.dst.valid ? slice(chars, 7, 0) : 0",
         (2, "before", "octet", 65, 238)),
        ("every_item_last", "last = tails", "last = offered", (4, "before", "accepted", 4, 0)),
        ("ignore_room", "!ending | room", "!ending | run", (8, "before", "accepted", 0, 4)),
    ],
    True: [
        ("miss_cancel", "last = tails | marks", "last = tails", (90, "after", "grant", 1, 4)),
    ],
}


def state(ir, n, arm):
    if arm == "library":
        units = ir["definitions"]
        call, = units["scanner"]["instances"].values()
        child = units[call["definition"]]
        require(len(units) == 2 and child["module"] == "trial$packet$$group_arbiter"
                and child["type_parameters"]["T"]["type"] == "uint[8]", list(units))
    else:
        units = {"scanner": ir}
    bits = sum(s["width"] for unit in units.values() for s in unit["signals"].values()
               if s["role"] == "register")
    require(bits == 2 + (n+1 if arm == "library" else 2*n), (arm, n, bits))
    return bits


def replay(work, exe, req, rows, engine, faults):
    run = isolated_run(work, exe, runtime=RUNTIME if engine == "interpreter" else ())
    sim = dict(req, sim="inputs.jsonl", engine=engine)
    requests = [sim]
    library = bool(req["library_roots"])
    if library:
        requests.append(dict(sim, library_roots=[]))
    for _, change, _ in faults:
        requests.append(dict(sim, **change))
    requests.append(sim)
    if engine == "interpreter":
        requests.append(dict(req, emit=[*FORMATS, "ir"]))
        requests.extend(dict(req, emit=FORMATS, **change) for _, change, _ in faults)
    data = "".join(json.dumps(r)+"\n" for r in requests).encode()
    raw = run("--session-v1", data=data, status=int(library))
    replies = list(map(json.loads, raw.splitlines()))
    require(len(replies) == len(requests), "missing replies")
    want = expected(rows)
    want[-1]["engine"] = engine
    cold = replies.pop(0)
    require(cold["ok"] and cold["trace"] == want and not cold["plan_reused"],
            (engine, cold.get("diagnostic")))
    if library:
        missing = replies.pop(0)
        require(not missing["ok"] and missing["diagnostic"]["code"] == "E_IMPORT"
                and "trace" not in missing and "artifacts" not in missing, missing.get("diagnostic"))
    for name, _, witness in faults:
        reply = replies.pop(0)
        diag = reply["diagnostic"]
        event = diag["event"]
        require(not reply["ok"] and diag["code"] == "E_MISMATCH" and
                tuple(event[k] for k in ("index", "phase", "signal", "expected", "actual"))
                == witness and reply["trace"] == want[:witness[0]-1], (engine, name, diag))
    retry = replies.pop(0)
    require(retry["ok"] and retry["trace"] == want, (engine, retry.get("diagnostic")))
    for build in replies:
        require(build["ok"], build.get("diagnostic"))
    return [build["artifacts"] for build in replies]


def check(work, exe, jit, arm, n, cancel):
    base = HERE / arm / "scanner.xum"
    source = (submitted(HERE / "answers") / arm / "1" / "scanner.xum" if cancel else base).read_text()
    require(source.partition("{")[0] == base.read_text().partition("{")[0], "changed signature")
    (work / base.name).write_text(source)
    req = request(arm, n)
    if arm == "library":
        copytree(ROOT, work / "lib")
        req["library_roots"] = ["lib"]
    inputs, outputs, rows, counts = workload(n, cancel=cancel)
    write_rows(work, rows, "inputs.jsonl")
    faults = []
    if arm == "library" and n == 3:
        for name, old, new, witness in MUTATIONS[cancel]:
            require(source.count(old) == 1, name)
            change = dict(overlays={"/project/scanner.xum": source.replace(old, new)})
            faults.append((name, change, witness))

    good, *mutants = replay(work, exe, req, rows, "interpreter", faults)
    replay(work, jit, req, rows, "orc", faults)
    bits = state(good["ir"], n, arm)
    result = dict(round=4 if cancel else 3, arm=arm, n=n, cycles=len(rows), counts=counts,
                  state=bits, engines=["interpreter", "orc"])
    result["cost"] = hardware(work, "scanner", good, inputs, outputs, rows)
    require(all(c["flops"] <= bits for c in result["cost"].values()), result)
    if mutants:
        result["faults"] = {}
        for mutant, (name, _, witness) in zip(mutants, faults, strict=True):
            hardware(work, "scanner", mutant, inputs, outputs, rows, fault=witness)
            result["faults"][name] = witness
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("static_orc", type=Path)
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    jit = args.static_orc.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        for arm in ARMS:
            result = verify(Path(tmp), exe, arm)
            require(result == dict(start=[4, "after", "grant", 2, 1],
                                   wrong=[4, "before", "accepted", 1, 0], reference=11), result)
    for cancel in (False, True):
        for n in (3, 5):
            for arm in ARMS:
                with TemporaryDirectory() as tmp:
                    print(json.dumps(check(Path(tmp), exe, jit, arm, n, cancel)), flush=True)
