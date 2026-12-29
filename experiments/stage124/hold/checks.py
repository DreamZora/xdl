"""Compare unsaved and saved projects against explicit instance and behavioral oracles."""
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate
from experiments.stage96.runner import EMIT, equal, session
from experiments.stage107.__main__ import expected, write_rows

from .fixtures import (AFFECTED, CHANGES, CLEAN, DELAYED, DIRTY, GARAGE_INPUTS,
                       HERE, INPUTS, OUTPUTS, garage, ports, rain)

LEAF = "gauge.xdl"
PROJECT = dict(version=1, top="rain.xdl", libs=["reach.xdl", LEAF, "watch.xdl"], emit=EMIT)
TICKETS = dict(version=1, top="garage.xdl", libs=["route.xdl", "lot.xdl"], emit=EMIT)


def hardware(work, exe, request, inputs, outputs, rows, bits):
    top = Path(request["top"]).stem
    cmd = [exe, request["top"]]
    for path in request["libs"]:
        cmd.extend(["--lib", path])
    for key, value in request.get("params", {}).items():
        cmd.extend(["-P", f"{key}={value}"])
    inputs = dict(clk=1, **inputs)
    (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], inputs))+"\n" for r in rows))
    (work / "bench.v").write_text(testbench(inputs, outputs, top, rows))
    observations = [pack(r[p], outputs) for r in rows for p in ("before", "expect") if p in r]
    costs = {}
    for fmt in FORMATS:
        costs[fmt], files = gate_cost(work, cmd, top, fmt, inputs, outputs)
        equal(costs[fmt]["flops"], bits, (top, fmt))
        for file in files:
            actual = simulate(work, file, top)
            for i, (want, got) in enumerate(zip(observations, actual, strict=True), 1):
                equal(got.split(), want, (top, fmt, file, "after" if i % 2 else "before", i//2 + 1))
    return dict(samples=len(rows), observations=len(observations), costs=costs)


def registers(artifacts):
    definitions = artifacts["ir"]["definitions"]
    return {path + "." + name: info["width"]
            for path, definition in artifacts["netmap"]["paths"].items()
            for name, info in definitions[definition]["signals"].items()
            if info["role"] == "register"}


def saved_vs_overlays(exe):
    """A successful but uncommitted edit must not replace the last good disk contents."""
    history, costs = {}, {}
    with TemporaryDirectory() as tmp:
        work = copytree(HERE / "rain", Path(tmp) / "live")
        cold = copytree(HERE / "rain", Path(tmp) / "saved")
        requests = []
        for name, source in CHANGES.items():
            write_rows(work, rain(source == DELAYED), name + ".jsonl")
            requests.append(dict(PROJECT, overlays={str(work / LEAF): source}, sim=name + ".jsonl"))
        live = session(work, exe, requests)
        for (name, source), reply in zip(CHANGES.items(), live, strict=True):
            (cold / LEAF).write_text(source)
            rows = list(rain(source == DELAYED))
            write_rows(cold, rows, name + ".jsonl")
            fresh, = session(cold, exe, [dict(PROJECT, sim=name + ".jsonl")])
            if name in ("reject", "moved"):
                equal(reply, fresh, name)
                equal(reply["ok"], False, name)
                equal("artifacts" in reply or "trace" in reply, False, name)
                diag = reply["diagnostic"]
                equal(diag["code"], "E_CONSTRAINT", name)
                equal(diag["instance"], "rain.harbor.probe", name)
                equal(diag["params"], {"W": 7}, name)
                equal(diag["primary"], dict(file=LEAF, line=3 if name == "reject" else 5,
                                            column=3, end_column=8), name)
                equal(diag["secondary"], dict(file="reach.xdl", line=5, column=14, end_column=19), name)
                history[name] = diag
                continue
            equal(reply["ok"] and fresh["ok"], True, name)
            for key in ("artifacts", "trace"):
                equal(reply[key] == fresh[key], True, (name, key))
            equal(reply["trace"], expected(rows), name)
            rebuilt = DIRTY + CLEAN if name == "open" else DIRTY if name in ("mark", "undo") else []
            equal(sorted(reply["rebuilt"]), sorted(rebuilt), name)
            equal(sorted(reply["reused"]), sorted(set(DIRTY + CLEAN) - set(rebuilt)), name)
            states = {"rain.clockwork.elapsed": 3}
            for path, width in AFFECTED.items():
                states[path + ".latest"] = width
                if source == DELAYED:
                    states[path + ".previous"] = width
            equal(registers(reply["artifacts"]), states, name)
            history[name] = dict(rebuilt=reply["rebuilt"], reused=reply["reused"],
                                 bits=sum(states.values()))
            if name in ("open", "mark"):
                costs[name] = hardware(cold, exe, PROJECT, INPUTS, OUTPUTS, rows, sum(states.values()))
    return dict(history=history, hardware=costs)


def ticket_case(exe, work, width, variant):
    rows = list(garage(width, variant))
    write_rows(work, rows, "hidden.jsonl")
    req = dict(TICKETS, params={"W": width}, sim="hidden.jsonl")
    reply, = session(work, exe, [req])
    equal(reply["ok"], True, reply.get("diagnostic"))
    equal(reply["trace"], expected(rows), width)
    states = {}
    for lane, w in (("west", width), ("employees", width + 1), ("east", width)):
        path = f"garage.{lane}.tickets"
        states[path + ".total"] = w
        if variant == "draft":
            states[path + ".queued"] = 1
    equal(registers(reply["artifacts"]), states, width)
    return hardware(work, exe, req, GARAGE_INPUTS, ports(width), rows, sum(states.values()))
