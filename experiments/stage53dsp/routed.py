"""Replay UP5K routed connections using a scalar-to-vector DSP pin adapter."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import re
import shutil
import subprocess
import tomllib

from xumi_tools.iceio import replay
from xumi_tools.iceproduct import mode, routed
from ..stage53io import NATIVE, LEGACY
from .sim import HERE, BENCH, PAIRS, digest, dsp, require, vectors


def packed_pins(hard, original):
    """Bind only this multiply mode. A missing data pin is never generally zero."""
    require(hard["type"] == "ICESTORM_DSP" and original["type"] == "SB_MAC16"
            and hard["parameters"] == original["parameters"], "different DSP mode parameters")
    signed, width = mode(hard)
    pins = hard["connections"]
    directions = hard["port_directions"]
    require(pins.keys() == directions.keys(), "missing pin direction")
    buses = {}
    ext = "SIGN_EXT" if signed and width == 16 else "ZERO"
    for pin in ("A", "B", "O"):
        n = 32 if pin == "O" else 16
        bits = []
        for i in range(n):
            key = f"{pin}_{i}"
            require(directions[key] == ("output" if pin == "O" else "input"), key)
            conn = pins[key]
            if pin != "O" and i >= 8:
                source = original["connections"][pin]
                if ext == "ZERO":
                    require(conn == [] and source[i] == "0", f"expected open ZERO at {key}")
                    bits.append("0")
                    continue
                require(conn == pins[pin+"_7"] and source[i] == source[7],
                        f"wrong SIGN_EXT at {key}")
            require(len(conn) == 1 and type(conn[0]) is int, f"missing {key}")
            bits.extend(conn)
        buses[pin] = bits
    active = {f"{pin}_{i}" for pin, bits in buses.items() for i, b in enumerate(bits) if b != "0"}
    require({name for name, conn in pins.items() if conn} == active, "unexpected DSP connection")
    require(set(original["connections"]) == set(buses), "changed mapped ports")
    return dict(hard, type="SB_MAC16", connections=buses,
                port_directions=dict(A="input", B="input", O="output")), ext


def adapt(design, source, contract, policy, signed):
    top = design["modules"]["top"]
    original = dsp(source["modules"]["Product"]["cells"])
    expected = (signed, 8 if policy == "dual" else 16)
    name, *_ = routed(top, contract, policy, expected)
    out = deepcopy(design)
    cells = out["modules"]["top"]["cells"]
    cells[name], ext = packed_pins(cells[name], original)
    return out, name, ext


def verilog_bench():
    # Same drive/sampling sequence as sim.py. Log all differences instead of
    # stopping at the first one, including X/Z bit positions in either dialect.
    text = BENCH.read_text()
    for old, new in (
        ("Product dut(.*);", "top dut(.clk(clk), .rst(rst), .a(a), .b(b), .result(result));"),
        ("input string phase", "input [55:0] phase"),
        ("%s %04h %04h", "%0s %016b %016b"),
        ("                $fatal(1);\n", ""),
        ("PASS %0d %0d", "END %0d %0d"),
    ):
        require(text.count(old) == 1, f"bench drift: {old}")
        text = text.replace(old, new)
    return text


def export(work, design):
    (work/"packed.json").write_text(json.dumps(design, sort_keys=True))
    subprocess.run(["yosys", "-qp", "read_json packed.json; write_verilog -noattr routed.v"],
                   cwd=work, check=True, timeout=60)
    return work/"routed.v"


def expected_differences(inputs, signed, swap):
    """Predict every discrepancy using the input values, never the observed trace."""
    result = pending = known = 0
    for edge, line in enumerate(inputs.splitlines(), 1):
        flags, a, b = int(line[0]), int(line[1:3], 16), int(line[3:5], 16)
        old, new = int(line[5:9], 16), int(line[9:], 16)
        if swap:
            a = (a & 252) | ((a & 1) << 1) | ((a & 2) >> 1)
        if signed:
            a, b = ((x ^ 128)-128 for x in (a, b))
        prior, result = result, 0 if flags & 1 else pending
        pending = 0 if flags & 1 else (a*b) & 65535
        samples = [] if edge == 1 else [("before", old, prior)]
        samples.append(("after", new, result))
        if flags & 2:
            samples.append(("assert", new, result))
        samples.append(("falling", new, result))
        if flags & 2:
            samples.append(("release", new, result))
        for phase, reference, actual in samples:
            known |= actual
            if not swap:
                require(reference == actual, "inconsistent integer model")
                # SB_IO can retain X only before the first high transition on each pad.
                if known == 65535:
                    continue
                word = "".join("x" if k == "0" else v
                               for k, v in zip(f"{known:016b}", f"{actual:016b}"))
            elif actual != reference:
                word = f"{actual:016b}"
            else:
                continue
            yield f"DIFF {edge} {phase} {reference:016b} {word}"


def audit(path, signed, dialect, swap, inputs):
    diffs = 0
    first = last = None
    seen_x = 0
    with path.open() as stream:
        if dialect == LEGACY or swap:
            for expected in expected_differences(inputs, signed, swap):
                actual = stream.readline().rstrip()
                require(actual == expected, f"expected {expected}, got {actual}")
                diffs += 1
                seen_x += actual.count("x")
                first = first or actual
                last = actual
            require(diffs, "missing negative observations")
        require(stream.read() == "END 65543 196630\n", "unexpected difference or incomplete run")
    return dict(differences=diffs, unknown_bits=seen_x, first=first, last=last)


def trial(build, root, model, reference, key, swap=False):
    op, variant = key.split("/")
    signed, policy = op == "smul", variant.split("-")[0]
    work = root/key/("swap" if swap else "base")
    work.mkdir(parents=True)
    report = reference["cases"][key]
    logical = reference["simulation"][op+"/"+("cluster" if policy == "auto" else policy)]
    target = HERE/"product.toml"
    require(digest(target) == report["target"], "changed target")
    contract = tomllib.loads(target.read_text())
    route, net = build/key/"routed.json", build/key/"net.json"
    for p in (route, net):
        require(digest(p) == report["products"][p.name], f"wrong input: {key}/{p.name}")
    raw, source = json.loads(route.read_bytes()), json.loads(net.read_bytes())
    packed, name, ext = adapt(raw, source, contract, policy, signed)
    require(name == report["cell"], "wrong DSP instance")
    cells = packed["modules"]["top"]["cells"]
    if swap:
        # Deliberate pin fault in a copy, after the original route passes structural checks.
        pins = cells[name]["connections"]["A"]
        pins[0], pins[1] = pins[1], pins[0]
    netlist = export(work, packed)
    bench, data, expected = (work/p for p in ("bench.v", "vectors.hex", "expected.log"))
    bench.write_text(verilog_bench())
    inputs = "".join(vectors(signed))
    data.write_text(inputs)
    expected.write_text("END 65543 196630\n")
    require(digest(BENCH) == logical["sha256"]["bench"]
            and digest(data) == logical["sha256"]["vectors"], "changed mapped inputs")
    active = Counter(c["type"] for c in cells.values())
    # Signed 16x16 has no ground cell for an extension by zero.
    logic = 33 if ext == "SIGN_EXT" else 34
    require(active == dict(ICESTORM_LC=logic, SB_IO=34, SB_GB=2, SB_MAC16=1), "wrong physical cells")
    results = {}
    for dialect in ([NATIVE] if swap else [NATIVE, LEGACY]):
        out = work/dialect
        check = replay(mode=dialect, model=model, netlist=netlist, bench=bench, inputs=[data],
                       expected=expected, out=out, top="bench")
        names = re.findall(r'\.scope module, "[^"]+" "([^"]+)"', (out/"run.vvp").read_text())
        require(Counter(names) == active + Counter(["bench", "top"]), "wrong elaborated primitives")
        require(check["run"]["warnings"] ==
                ["bench.v:10: warning: output port result is coerced to inout."], "unexpected warning")
        threads = check["run"]["init_threads"]
        require(threads == (logic+1 if dialect == LEGACY else 0), "unexpected declaration scheduling")
        details = audit(out/"run.log", signed, dialect, swap, inputs)
        require(check["status"] == ("mismatch" if details["differences"] else "match"),
                "unexpected replay status")
        results[dialect] = dict(**details, status=check["status"], trace=check["trace"],
                                init_threads=threads, probe=check["probe"]["samples"])
    return dict(sha256={p.name: digest(p) for p in (route, net, netlist, bench, data, work/"packed.json")},
                active=active, extension=ext, pairs=PAIRS, edges=65543, observations=196630,
                swap_a=swap, runs=results), check["tools"]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("build", "model", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--jobs", type=int, default=4)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    args.out.mkdir(parents=True)
    reference = json.loads((HERE/"results.json").read_bytes())
    jobs = {f"{op}/{policy}-41": False for op in ("umul", "smul")
            for policy in ("auto", "cluster", "dual")}
    jobs["smul/dual-41/swap"] = True
    with ThreadPoolExecutor(args.jobs) as pool:
        futures = {name: pool.submit(trial, args.build, args.out, args.model, reference,
                                     name.removesuffix("/swap"), fault) for name, fault in jobs.items()}
        cases, tools = {}, None
        for name, future in futures.items():
            cases[name], current = future.result()
            require(tools is None or tools == current, "simulator changed during replay")
            tools = current
            print(name, {k: v["differences"] for k, v in cases[name]["runs"].items()}, flush=True)
    tools.update(yosys=digest(Path(shutil.which("yosys"))), model=digest(args.model))
    data = json.dumps(dict(cases=cases, tools=tools), indent=2, sort_keys=True)+"\n"
    (args.out/"routed.json").write_text(data)
    if args.compare:
        require(data == (HERE/"routed.json").read_text(), "changed route replay")


if __name__ == "__main__":
    main()
