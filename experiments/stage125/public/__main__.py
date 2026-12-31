"""Cross-check typed directions on sampling and order flow against bit-level pins."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.engineering.sampling import vectors
from experiments.example_history import ROOT as BASELINE
from experiments.stage7a.runner import check_ports
from experiments.stage13.hardware import logic
from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import FORMATS, simulate
from experiments.stage96.runner import EMIT, session
from experiments.stage107.__main__ import expected, write_rows
from . import queue

HERE = Path(__file__).resolve().parent
LIVE = HERE.parents[2] / "examples/sampling"
PINS = {
    "readout": "clk rst request_words request_cursor request_valid request_ready "
               "reply_value reply_hit reply_valid reply_ready",
    "queue": "clk rst src_data src_valid src_status dst_data dst_valid dst_status send_now negative",
}
SIZES = {"readout": [(2, 3, 4), (1, 1, 1), (3, 5, 7)], "queue": [(5,), (1,), (65,)]}


def sources(top, typed):
    if top == "queue":
        return queue.files(typed)
    # Compare the removed flat pin layout against the live typed example.
    root = LIVE if typed else BASELINE / "examples/sampling"
    top = root / "typed" if typed else root
    picker = root / ("typed" if typed else "compact")
    suffix = ".xum" if typed else ".xdl"
    return {name + ".xum": (folder / (name + suffix)).read_text()
            for name, folder in (("readout", top), ("pick", picker), ("slot", root))}


def configuration(top, size):
    if top == "queue":
        return {"W": size[0]}, *queue.case(*size)
    r, c, w = size
    rows = vectors(r, c, w)
    if size == (2, 3, 4):
        # The published nine-cycle stimulus must stay a prefix of the full run.
        require(list(map(json.loads, (LIVE / "short.jsonl").read_text().splitlines())) == rows[:9],
                "changed short trace")
    inputs = dict(clk=1, rst=1, request_words=r*c*w,
                  request_cursor=max(1, (r-1).bit_length())+max(1, (c-1).bit_length()),
                  request_valid=1, reply_ready=1)
    outputs = dict(request_ready=1, reply_value=w, reply_hit=1, reply_valid=1)
    return dict(ROWS=r, COLS=c, W=w), inputs, outputs, rows, {}


def hardware(work, top, art, inputs, outputs, rows, fault=None):
    require(list(outputs) == [p for p in PINS[top].split() if p in outputs], "output order")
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
                require(list(module["ports"]) == PINS[top].split(), (fmt, list(module["ports"])))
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


def layouts(top, art, typed, params):
    """Match both directions, including the physical child-pin sources."""
    sig, mapping = art["signature"], art["netmap"]
    defs = art["ir"]["definitions"]
    parent = mapping["definitions"][top]
    site = "sample" if top == "readout" else "stage"
    child = parent["instances"][site]
    leaf = defs[child["definition"]]
    root_pins = sig["inputs"] | sig["outputs"]
    bindings = {}
    links = ({"request": "src", "reply": "dst"} if top == "readout"
             else {"src": "src", "dst": "dst"})
    for pin, info in sig["interface_pins"].items():
        prefix, field = info["path"].split(".")
        target = links[prefix] + "_" + field
        require(info == parent["interface_pins"][pin], pin)
        edge = child["pins"][target]
        if pin in sig["inputs"]:
            require(edge["references"] == [pin], (pin, edge))
        else:
            drivers = parent["signals"][pin]["drivers"]["drive"]
            require(drivers["references"] == [site + "." + target], (pin, drivers))
        for fmt in FORMATS:
            position = edge[fmt]
            require(position["name"] == target and
                    target in art[fmt].splitlines()[position["line"]-1], (fmt, pin, target))
        layout = root_pins[pin].get("layout")
        require(layout == leaf["signals"][target].get("layout"), (pin, layout))
        if layout:
            bindings[pin] = layout["name"]
    if not typed:
        require(not bindings, bindings)
    elif top == "readout":
        require(bindings == {"request_words": "Grid", "request_cursor": "Cursor"}, bindings)
        w = root_pins["request_words"]["layout"]
        require(w["shape"] == [params["ROWS"], params["COLS"]] and
                w["element"] == f"sint[{params['W']}]", w)
        row, col = root_pins["request_cursor"]["layout"]["fields"]
        require((row["low"], col["low"]) == (max(1, (params["COLS"] - 1).bit_length()), 0),
                (row, col))
    else:
        require(bindings == {"src_data": "Job", "dst_data": "Job", "src_status": "Receipt",
                             "dst_status": "Receipt"}, bindings)
        job = root_pins["src_data"]["layout"]
        require(job == leaf["type_parameters"]["T"] == leaf["signals"]["held"]["layout"], job)
        tag, delta = job["fields"]
        require(tag["layout"]["name"] == "Label" and delta["type"] == f"sint[{params['W']}]",
                (tag, delta))
        mode, ticket = root_pins["dst_status"]["layout"]["fields"]
        require(mode["layout"]["variants"] == ["Hold", "Take", "Drop"] and
                (mode["low"], ticket["low"]) == (2, 0), (mode, ticket))
    return bindings


def snapshot(reply):
    return {k: reply.get(k) for k in ("ok", "diagnostic", "trace", "artifacts")}


def edits(work, exe, top, typed, files, req, original):
    if top == "readout":
        changes = [("pick.xum", "Grid[ROWS, COLS]", "Grid[COLS, ROWS]")]
        if typed:
            changes.append(("readout.xum", "sint[W]", "uint[W]"))
    elif typed:
        changes = [("slot.xum", "Hold, Take, Drop", "Hold, Drop, Take"),
                   ("slot.xum", "mode: Decision, ticket: uint[2]", "ticket: uint[2], mode: Decision")]
    else:
        changes = [("slot.xum", "slice(dst.status, 3, 2)", "slice(dst.status, 1, 0)")]
    results = []
    for leaf, old, new in changes:
        require(old in files[leaf], old)
        mutant = files[leaf].replace(old, new, 1)
        bad = dict(req, overlays={str(work / leaf): mutant})
        compile_only = {k: v for k, v in bad.items() if k != "sim"}
        warm, compiled, failed, undo = session(work, exe, [req, compile_only, bad, req])
        cold, = session(work, exe, [bad])
        require(snapshot(warm) == snapshot(undo) == snapshot(original), "recovery")
        require(snapshot(failed) == snapshot(cold) and not failed["ok"], "first failure")
        diagnostic = failed["diagnostic"]
        if typed:
            require(not compiled["ok"] and compiled["diagnostic"] == diagnostic and
                    diagnostic["code"] == "E_TYPE", diagnostic)
            location = diagnostic["primary"]
            target = "sample.src" if top == "readout" else "stage.src"
            line = files[req["top"]].splitlines()[location["line"]-1]
            require(target in line and "connect " in line, diagnostic)
        else:
            require(compiled["ok"] and all(compiled["artifacts"][fmt] for fmt in FORMATS),
                    "old type boundary lost")
            require(diagnostic["code"] == "E_MISMATCH", diagnostic)
            event = diagnostic["event"]
            first = ((6, "after", "reply_value", 6, 0) if top == "readout"
                     else (2, "after", "src_status", 1, 5))
            require(tuple(event[k] for k in ("index", "phase", "signal", "expected", "actual"))
                    == first, event)
            _, inputs, outputs, rows, _ = configuration(top, SIZES[top][0])
            hardware(work, top, compiled["artifacts"], inputs, outputs, rows, first)
        results.append(dict(leaf=leaf, replacement=new, first=diagnostic))
    return results


def native(work, jit, requests, configs, top):
    """A 124-bit delta plus label crosses the 128-bit boundary; no implicit fallback."""
    commands = [dict(req, engine="orc", emit=[]) for req in requests]
    if top == "queue":
        width = 124
        write_rows(work, queue.case(width)[2], "wide.jsonl")
        wide = dict(commands[0], params={"W": width}, sim="wide.jsonl")
        commands.extend((wide, dict(wide, engine="interpreter"), commands[0]))
    results = session(work, jit, commands)
    evidence = {"checked": sum(len(cfg[3]) for cfg in configs)}
    for (_, _, _, rows, _), reply in zip(configs, results[:len(configs)], strict=True):
        want = expected(rows)
        want[-1]["engine"] = "orc"
        require(reply["ok"] and reply["trace"] == want, reply.get("diagnostic"))
    if top == "queue":
        refused, interpreter, recovered = results[-3:]
        require(not refused["ok"] and refused["diagnostic"]["code"] == "E_TARGET", refused)
        require(interpreter["ok"] and interpreter["trace"] == expected(queue.case(width)[2]),
                interpreter.get("diagnostic"))
        require(recovered["ok"] and recovered["trace"] == results[0]["trace"], "ORC recovery")
        evidence["wide"] = {"word_bits": width + 5, "refusal": refused["diagnostic"]["code"],
                            "interpreter_checked": interpreter["trace"][-1]["checked"]}
    return evidence


def project(exe, top, typed, jit=None):
    files = sources(top, typed)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name, text in files.items():
            (work / name).write_text(text)
        configs = [configuration(top, size) for size in SIZES[top]]
        requests = []
        for i, (params, _, _, rows, _) in enumerate(configs):
            name = f"{i}.jsonl"
            write_rows(work, rows, name)
            requests.append(dict(version=1, top=top+".xum", params=params, libs=list(files)[1:],
                                 emit=EMIT, sim=name))
        hot = session(work, exe, [*requests, requests[0], requests[0]])
        require(hot[-1]["ok"] and hot[-1]["plan_reused"] and not hot[-1]["rebuilt"], top)
        require(snapshot(hot[0]) == snapshot(hot[-2]) == snapshot(hot[-1]), top)
        result = dict(ports=PINS[top].split(), cases=[])
        for req, item, config in zip(requests, hot[:-2], configs, strict=True):
            params, inputs, outputs, rows, traffic = config
            cold, = session(work, exe, [req])
            require(item["ok"], item.get("diagnostic"))
            require(snapshot(item) == snapshot(cold) and item["trace"] == expected(rows), params)
            art = item["artifacts"]
            fields = layouts(top, art, typed, params)
            costs = hardware(work, top, art, inputs, outputs, rows)
            result["cases"].append(dict(params=params, samples=len(rows), traffic=traffic,
                                        layouts=fields, costs=costs))
        result["errors"] = edits(work, exe, top, typed, files, requests[0], hot[0])
        if jit:
            result["orc"] = native(work, jit, requests, configs, top)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--jit", type=Path, help="check ORC behavior and the 129-bit limit")
    args = parser.parse_args()
    report = {}
    for circuit in ("readout", "queue"):
        plain = project(args.baseline.resolve(), circuit, False)
        typed = project(args.candidate.resolve(), circuit, True, args.jit and args.jit.resolve())
        for lhs, rhs in zip(plain["cases"], typed["cases"], strict=True):
            require(lhs["costs"] == rhs["costs"], (circuit, lhs["params"], lhs, rhs))
        report[circuit] = dict(plain=plain, typed=typed)
    print(json.dumps(report, indent=2, sort_keys=True))
