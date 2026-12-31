"""Trace 8a netlists through source edits and three Yosys snapshots."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from subprocess import PIPE, Popen
from tempfile import TemporaryDirectory

from ..rtl_map import audit, behavior
from ..rtl_map.__main__ import CORE, TRACE, exports, invoke
from ..rtl_map.audit import require, token
from ..syntax.check import simulate
from ..syntax.verify_rtl import ROOT, run
from . import tracking_opt as opt

DIRECT = ("rtlil", "gates")
FORMATS = ("sv", "v", *DIRECT)
EMIT = [*FORMATS, "netmap"]


def _contains(actual, expected, key):
    if isinstance(expected, dict):
        for name, value in expected.items():
            _contains(actual[name], value, f"{key}.{name}")
    else:
        require(actual == expected, f"netmap changed existing {key}")


def _locations(folder, mapping, text, target, plain):
    lines = text.splitlines()
    expected = dict(sha256=sha256(text.encode()).hexdigest(), lines=len(lines))
    require(mapping["outputs"][target] == expected, f"{target} bytes")
    require(any(r"attribute \src " in line for line in lines) != plain, f"{target} src mode")
    seen = set()
    driver_count = 0
    for symbol, unit in mapping["definitions"].items():
        src = (folder / unit["source"]).read_bytes().splitlines()
        start = unit[target]["line"]
        end = lines.index("end", start) + 1

        def source(n, at):
            token(src, at)
            if not plain:
                path = unit["source"]
                line = at["line"]
                span = f"{path}:{line}.{at['column']}-{line}.{at['end_column']}"
                require(n >= 2 and lines[n-2].strip() == f'attribute \\src "{span}"', span)

        def words(record, name=None):
            n = record["line"]
            require(start <= n < end and n not in seen, f"{target}:{n} outside {symbol} or duplicate")
            if name is not None:
                require(record["name"] == name, f"{target}:{n} expected {name}")
            seen.add(n)
            return lines[n-1].split()

        require(words(unit[target], symbol) == ["module", "\\" + symbol], symbol)
        source(start, unit["at"])
        for name, sig in unit["signals"].items():
            source(sig[target]["line"], sig["source"])
            wire = name.replace(".", "$")
            w = words(sig[target], wire)
            require(w[:3] == ["wire", "width", str(sig["msb"]+1)] and w[-1] == "\\" + wire, name)
            for kind, driver in sig.get("drivers", {}).items():
                loc = driver[target]
                n = loc["line"]
                require(start <= n < end, f"{wire}.{kind} outside definition")
                if kind in ("drive", "bind"):
                    require(lines[n-1].split()[:2] == ["connect", "\\" + wire], wire)
                else:
                    stop = loc["end_line"]
                    require(n < stop < end and lines[n-1].lstrip().startswith("cell ")
                            and lines[stop-1].strip() == "end", f"{wire}.{kind} span")
                    outputs = [row.split(maxsplit=2)[2] for row in lines[n:stop]
                               if row.strip().startswith(r"connect \Q ")]
                    expect = ["\\" + wire]
                    if target == "gates" and sig["msb"]:
                        expect = [f"\\{wire} [{i}]" for i in range(sig["msb"]+1)]
                    require(outputs == expect, f"{wire}.{kind} Q bit order")
                driver_count += 1
        for name, call in unit["instances"].items():
            source(call[target]["line"], call["source"])
            cell = words(call[target], name)
            require(cell == ["cell", "\\" + call["definition"], "\\" + name], name)
            finish = lines.index("  end", call[target]["line"]) + 1
            for pin, item in call["pins"].items():
                w = words(item[target], pin)
                require(call[target]["line"] < item[target]["line"] < finish
                        and w[:2] == ["connect", "\\" + pin], f"{name}.{pin}")
                if item["direction"] == "output":
                    require(w[2:] == ["\\" + item["wire"].replace(".", "$")], pin)
        generated = unit["netlists"][target]
        for name, wire in generated["wires"].items():
            w = words(wire)
            source(wire["line"], wire["source"])
            require(w[:3] == ["wire", "width", str(wire["msb"]+1)]
                    and w[-1].lstrip("\\") == name, name)
        for name, cell in generated["cells"].items():
            w = words(cell)
            source(cell["line"], cell["source"])
            require(w == ["cell", cell["type"], name], name)
            finish = lines.index("  end", cell["line"])
            require(lines[finish-1].strip().split(maxsplit=2)[2] == cell["output"], name)
    # A missing primitive or temporary must not disappear from the denominator.
    declarations = {n for n, line in enumerate(lines, 1)
                    if line.lstrip().startswith(("module ", "wire ", "cell "))}
    require(declarations <= seen, f"{target} unmapped declarations {sorted(declarations-seen)[:5]}")
    return len(seen) + driver_count


def _fresh(folder, compiler, req):
    rtl = exports(folder, compiler, req)
    sizes = audit.audit(folder, rtl)
    mapping = json.loads(invoke(folder, compiler, req, "--emit", "netmap"))
    for key, value in rtl["map"].items():
        if key != "format":
            _contains(mapping[key], value, key)
    files = {key: rtl[key] for key in ("sv", "v")}
    for target in DIRECT:
        files[target] = invoke(folder, compiler, req, "--emit", target)
        sizes[target] = _locations(folder, mapping, files[target], target, req["no_source_comments"])
    (folder / "active.json").write_text(json.dumps(mapping))
    options = ["--verify-map", "active.json"]
    for key, text in files.items():
        (folder / key).write_text(text)
        options.extend([f"--verify-{key}", key])
    verified = json.loads(invoke(folder, compiler, req, *options))
    require(verified["ok"] and set(verified["verified"]) == {"map", *FORMATS}, "verification scope")
    return dict(files, netmap=mapping), sizes


def _behavior(folder, files, step, swapped, inspect):
    reference = list(behavior.vectors(step))
    evidence = {}
    for target in DIRECT:
        snapshots = opt.snapshots(folder, files[target])
        if inspect:
            evidence[target] = opt.observe(snapshots, target, files["netmap"])
        if swapped:
            try:
                opt.observe(snapshots, target, files["netmap"])
            except ValueError as exc:
                require("TraceTop.left.value -> a" in str(exc), str(exc))
            else:
                raise ValueError(f"{target} missed swapped return")
            behavior._require_fault(lambda: simulate(folder, behavior.PORTS, reference, "v"), "vvp",
                                    "sample 2: a=00100101 before_a=11111111 inputs=")
        simulate(folder, behavior.PORTS, list(behavior.vectors(step, swapped)), "v")
    return evidence


def _trace(folder, compiler, server):
    original = {p.name: p.read_text() for p in (ROOT/"examples/mapping").glob("*.xum*")}
    rows, bases, evidence = [], {}, {}
    for edit in ("original", "plain", "shift_plain", "shift", "unshift", "step", "swap",
                 "restore", "budget", "final"):
        files = original.copy()
        plain = edit in ("plain", "shift_plain")
        step = 2 if edit == "step" else 1
        if edit.startswith("shift"):
            files["TraceLane.xum"] = "// moved\n" + files["TraceLane.xum"]
        if edit == "swap":
            files["TraceTop.xum"] = files["TraceTop.xum"].replace(
                "drive a = left.value", "drive a = right.value").replace(
                "drive b = right.value", "drive b = left.value")
        if edit == "budget":
            files["board.xumt"] = files["board.xumt"].replace("1.1ns", "1.2ns")
        for path, text in files.items():
            (folder / path).write_text(text)
        req = dict(TRACE, params={"RIGHT_STEP": step}, no_source_comments=plain)
        server.stdin.write(json.dumps(dict(req, emit=EMIT)) + "\n")
        server.stdin.flush()
        reply = json.loads(server.stdout.readline())
        require(reply["ok"], reply.get("diagnostic"))
        cold, locations = _fresh(folder, compiler, req)
        require(reply["artifacts"] == cold, f"{edit} hot and cold artifacts differ")
        mapping = cold["netmap"]
        audit.trace(mapping, step, edit == "swap", edit == "budget")
        row = dict(edit=edit, locations=locations, rebuilt=reply["rebuilt"], reused=reply["reused"],
                   rebound=reply["timing_rebound"], outputs=mapping["outputs"])
        base_file = f"base-{plain}.json"
        if edit in ("original", "plain"):
            bases[plain] = cold
            (folder / base_file).write_text(json.dumps(mapping))
        base = bases[plain]
        if edit in ("original", "plain", "step", "swap"):
            report = _behavior(folder, cold, step, edit == "swap", edit in ("original", "plain"))
            if report:
                evidence[edit] = report
            row["samples_per_netlist"] = 260
        if edit in ("unshift", "restore", "final"):
            require(cold == base, f"{edit} failed to restore")
        if edit in ("shift_plain", "budget"):
            require(all(cold[k] == base[k] for k in FORMATS), f"{edit} changes hardware")
        if edit.startswith("shift"):
            lane = mapping["definitions"][opt.LANE]
            require(lane["signals"]["count"]["source"]["line"] == 7, "shifted count")
        if edit == "step":
            require(opt.LANE in reply["reused"] and "TraceLane$STEP$2" in reply["rebuilt"],
                    "wrong specialization invalidation")
        if edit == "budget":
            require(not row["rebuilt"] and row["rebound"], "changed hardware on timing edit")
        if edit.startswith("shift") or edit in ("budget", "swap", "step"):
            msg = invoke(folder, compiler, req, "--verify-map", base_file, error="E_STALE_MAP")
            row["stale_map"] = msg
            if edit == "swap":
                require(all(s in msg for s in ("TraceTop.xum:9:", "TraceTop.a", "left.value",
                                               "right.value")), msg)
                row["first_mismatch"] = behavior.FIRST
            if edit in ("shift", "step"):
                for target in DIRECT:
                    (folder / "old").write_text(base[target])
                    invoke(folder, compiler, req, "--verify-map", "active.json",
                           f"--verify-{target}", "old", error="E_STALE_RTL")
                row["stale_files"] = DIRECT
        rows.append(row)
    lane = original["TraceLane.xum"].replace("count ^ data", "count | data")
    (folder / "TraceLane.xum").write_text(lane)
    isolated, _ = _fresh(folder, compiler, dict(TRACE, no_source_comments=True))
    evidence["isolated_or"] = opt.observe(opt.snapshots(folder, isolated["gates"]), "gates",
                                         isolated["netmap"], isolated=True)
    return dict(edits=rows, observations=evidence)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == compiler:
        parser.error("choose a separate output path")
    digest = sha256(compiler.read_bytes()).hexdigest()
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        with Popen([compiler, "--session-v1"], cwd=folder, text=True, stdin=PIPE, stdout=PIPE) as server:
            report = _trace(folder, compiler, server)
            server.stdin.close()
            require(server.wait(timeout=10) == 0 and not server.stdout.read(), "session exit")
        report["core"] = []
        for source in (CORE["top"], *CORE["libs"]):
            (folder / source).write_bytes((ROOT/"examples/rv32"/source).read_bytes())
        for plain in (False, True):
            files, locations = _fresh(folder, compiler, dict(CORE, no_source_comments=plain))
            audit.core(files["netmap"])
            report["core"].append(dict(comments=not plain, locations=locations,
                                       outputs=files["netmap"]["outputs"]))
        report.update(compiler_sha256=digest, yosys=run(folder, "yosys", "-V").strip(),
                      iverilog=run(folder, "iverilog", "-V").splitlines()[0])
    require(digest == sha256(compiler.read_bytes()).hexdigest(), "compiler changed")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print("TraceTop matched ten clean builds and four 260-sample replays per netlist")
    print("Core32 locations", [c["locations"] for c in report["core"]])


if __name__ == "__main__":
    main()
