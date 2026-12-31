"""Run Xumi register substitution, iCE40 mapping and clock-model checks."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from ..project_manifest.__main__ import digest, invoke
from ..project_manifest.targets import resolve
from . import EXAMPLES, HERE, hash_file, model, require
from .binding import bind, render, select
from .clocks import check, relation, verify_events
from .register import register


def version(tool):
    result = subprocess.run([tool, "-V"], capture_output=True, text=True, timeout=15, check=True)
    return (result.stdout or result.stderr).splitlines()[0]


def negative(compiler, external, events):
    """Require separate diagnostics even when a good binding exists elsewhere."""
    errors = {}

    def rejects(name, expected, operation):
        try:
            operation()
        except ValueError as exc:
            require(str(exc).startswith(expected+":"), "E_DIAGNOSTIC", str(exc))
            errors[name] = str(exc)
            return
        raise ValueError(f"{name}: missing {expected}")

    t = resolve(EXAMPLES/"ice40.toml")
    config = t.primitive.config
    candidate = select(t)
    rejects("missing_external", "E_MODEL", lambda: model(t, candidate))
    rejects("changed_external", "E_STALE_MODEL", lambda: model(t, candidate, HERE/"register.sv"))
    rejects("missing_pin", "E_PIN", lambda: render(config["logical"], candidate | dict(inputs={})))
    candidate["device"] = "not_available"
    rejects("wrong_device", "E_DEVICE", lambda: select(t))
    config["registers"].append(deepcopy(candidate))
    rejects("duplicate", "E_AMBIGUOUS", lambda: select(t))

    cmd = [compiler, "SampleTop.xdl", "--lib", "SampleReg.xdl"]
    timing = json.loads(invoke(EXAMPLES, cmd, "--emit", "timing"))
    sink = json.loads(invoke(EXAMPLES, [compiler, "FastToggle.xdl"], "--emit", "timing"))
    graph = json.loads(invoke(EXAMPLES, cmd, "--emit", "ir"))
    mapping = json.loads(invoke(EXAMPLES, cmd, "--emit", "map"))
    rtl = invoke(EXAMPLES, cmd, "--emit", "v").decode()
    t = resolve(EXAMPLES/"xdl.toml")
    config = t.primitive.config
    candidate = select(t)
    rejects("stale_rtl", "E_STALE_RTL",
            lambda: bind(config, candidate, rtl+"\n", graph, mapping, timing))
    pll = config["pll"]
    rejects("missing_pll", "E_MODEL", lambda: model(t, pll | dict(model="missing")))
    for field, value, code in (("relation", "unknown", "E_RELATION"),
                               ("clock_owner", "both", "E_CLOCK_OWNER"),
                               ("multiply", 9, "E_PARAMETER"),
                               ("output_hz", 199999999, "E_RATE")):
        rejects(field, code, lambda: relation(pll | {field: value}, timing, sink))
    changed = deepcopy(sink)
    changed["clocks"][0]["fall_ns"] = "2"
    rejects("wrong_duty", "E_WAVEFORM", lambda: relation(pll, timing, changed))
    altered = [name+" "+" ".join(map(str, values)) for name, group in events.items() for values in group]
    altered[altered.index("RISE 55000 1")] = "RISE 55001 1"
    rejects("edge_late", "E_EVENT", lambda: verify_events(altered))
    with TemporaryDirectory() as tmp:
        work = Path(tmp)/"probe"
        shutil.copytree(EXAMPLES, work)
        board = work/"SampleTop.xdl"
        board.write_text(board.read_text().replace("20ns", "10ns"))
        changed = json.loads(invoke(work, cmd, "--emit", "timing"))
        rejects("board_clock", "E_INPUT_CLOCK", lambda: relation(pll, changed, sink))
        shutil.copyfile(EXAMPLES/board.name, board)
        p = work/"packages/cells.toml"
        p.write_text(p.read_text().replace('E = ["enable", "rst"]', 'E = ["enable"]'))
        rejects("regressed_binding", "E_SIM",
                lambda: register(work/"ice40.toml", compiler, external, {}))
    return errors


def run(compiler, external, sta, keep):
    target = resolve(EXAMPLES/"xdl.toml")
    versions = {tool: version(tool) for tool in ("iverilog", "vvp", "yosys")}
    for name, value in target.toolchain.config.items():
        if name in versions:
            require(value in versions[name].split(), "E_TOOL", versions[name])
    sources = {name: hash_file(EXAMPLES/name) for name in
               ("FastToggle.xdl", "SampleTop.xdl", "SampleReg.xdl", "controls.jsonl")}
    result = dict(tools=versions, compiler=hash_file(compiler), sources=sources,
                  version=invoke(EXAMPLES, [compiler, "--version"]).decode().strip(), registers={})
    durations = {}
    cache = {}
    sequence = []
    for label, name in (("A", "xdl"), ("B", "ice40"), ("A_again", "xdl")):
        start = perf_counter()
        row, hit = register(EXAMPLES/(name+".toml"), compiler, external, cache,
                            keep/label if keep else None)
        durations[label] = round(perf_counter()-start, 4)
        sequence.append(hit)
        if label == "A_again":
            require(row == result["registers"]["A"], "E_RESTORE", label)
        else:
            result["registers"][label] = row
    a, b = result["registers"].values()
    require(sequence == [False, False, True] and a["rtl"] == b["rtl"] and a["mapping"] == b["mapping"]
            and a["lock"] != b["lock"] and a["bound"] != b["bound"], "E_RESTORE", sequence)
    result["binding_cache_hits"] = sequence
    with TemporaryDirectory() as tmp:
        copy = Path(tmp)/"relocated"
        shutil.copytree(EXAMPLES, copy)
        dep = copy/"packages/LabReg.v"
        dep.write_text(dep.read_text()+"// revision\n")
        new, hit = register(copy/"xdl.toml", compiler, external, cache)
        require(not hit and new["lock"] != a["lock"] and new["model"] != a["model"] and
                new["rtl"] == a["rtl"] and new["tests"] == a["tests"], "E_INVALIDATION", dep.name)
        result["model_edit"] = dict(cache_hit=hit, model=new["model"], lock=new["lock"])
    start = perf_counter()
    result["pll"] = check(compiler, sta, keep/"clock" if keep else None)
    durations["clock"] = round(perf_counter()-start, 4)
    result["rejections"] = negative(compiler, external, result["pll"]["events"])
    require(result["compiler"] == hash_file(compiler) and hash_file(external) == b["model"]
            and all(hash_file(EXAMPLES/n) == h for n, h in sources.items())
            and all(digest(resolve(EXAMPLES/n).lock()) == r["lock"]
                    for n, r in (("xdl.toml", a), ("ice40.toml", b))), "E_STALE_INPUT", "final hashes")
    return result, durations


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--ice40", required=True, type=Path, help="Yosys 0.52 ice40/cells_sim.v")
    cli.add_argument("--sta", help="OpenSTA 2.0.17 executable for pin-only clock readback")
    cli.add_argument("--keep", type=Path, help="new directory for bindings and generated constraints")
    output = cli.add_mutually_exclusive_group()
    output.add_argument("--json", type=Path)
    output.add_argument("--check", type=Path, help="require agreement with a complete archive")
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    external = args.ice40.resolve(strict=True)
    if args.json and args.json.resolve() in (compiler, external):
        cli.error("choose a separate report path")
    if args.keep:
        args.keep.mkdir(parents=True)
    sta = shutil.which(args.sta) if args.sta else None
    if args.sta and not sta:
        cli.error(f"OpenSTA executable not found: {args.sta}")
    data, durations = run(compiler, external, Path(sta).resolve() if sta else None, args.keep)
    for label, row in data["registers"].items():
        print(label, row["target"]["device"], {k: v["matched"] for k, v in row["tests"].items()})
    print("PLL", len(data["pll"]["events"]["SINK"]), "sink samples,",
          len(data["rejections"]), "negative checks, elapsed seconds", durations)
    if args.check:
        expected = json.loads(args.check.read_text())
        for key in sorted(set(expected) | set(data)):
            require(key in expected and key in data and digest(expected[key]) == digest(data[key]),
                    "E_ARCHIVE", key)
        print("Archive verified")
    if args.json:
        args.json.write_text(json.dumps(data, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1)
