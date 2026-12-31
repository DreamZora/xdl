"""Regenerate in isolation, inject one fault at a time, and replay the frozen pin oracle."""

import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.axi_lite.protocol import structural_ports
from experiments.stage6a.oracle import vectors_text
from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import edit
from experiments.stage97.protocols.apb.__main__ import hardware
from experiments.stage97.protocols.monitor import trace
from experiments.stage141events.__main__ import sandbox
from experiments.stage151.fabric.__main__ import HERE as BASELINE, INGRESS, PANEL
from .oracle import BASES, audit, ports, suite


HERE = Path(__file__).resolve().parent
LIBS = ["--lib", "out/banks/panel.xum", "--library-root", "windows", "--library-root", "ingress"]
LIMITS = {2: (488, 1250, 24), 3: (536, 1600, 26)}


def check_header(out, count):
    # Compile the two generated headers together, including actual MMIO addresses.
    lines = ['#include "windows.h"', '#include "banks/panel.h"',
             f'_Static_assert(WINDOW_COUNT == {count} && WINDOW_SIZE == 32, "shape");',
             f'#ifdef WINDOW_{count}_BASE', '#error unexpected target', '#endif']
    for i, base in enumerate(BASES[:count]):
        name = f"WINDOW_{i}"
        lines.extend([f'_Static_assert({name}_ACCESS == {(3, 3, 2)[i]}, "access");',
                      f'_Static_assert({name}_DOMAIN == 0, "domain");'])
        for register, offset in (("GAIN", 0), ("VERSION", 4), ("PENDING", 8), ("ERRORS", 12)):
            lines.append(f'_Static_assert({name}_BASE + PANEL_{register}_OFFSET == {base + offset},'
                         f' "{name}.{register}");')
    (out/"addresses.c").write_text("\n".join(lines) + "\n")
    call(out, "cc", "-std=c11", "-Werror", "-fsyntax-only", "addresses.c")


def reject(work, box):
    invalid = {
        "overlap": ("0x8000", "0x4000", "BASE[i] != BASE[j]", "i=1, j=2"),
        "alignment": ("0x8000", "0x8001", "BASE[i] % 32 == 0", "i=2"),
        "unknown_master": ("3, 3, 2", "3, 3, 4", "ACCESS[i] <= 3", "i=2"),
    }
    original = (work/"three.toml").read_text()
    for name, (old, new, rule, point) in invalid.items():
        (work/"bad.toml").write_text(edit(original, old, new))
        for target in ("fabric.xum", "windows.h"):
            err = call(work, *box, "expand", target + ".in", "--config", "bad.toml",
                       "-o", "/out/bad/" + target, fails=True)
            require(f"E_REQUIRE: expected {rule} [{point}]" in err, (name, target, err))
            require(not (work/"out/bad").exists(), (name, "unexpected publication"))
    return list(invalid)


def prepare(work, compiler, count, monitor):
    config = "two.toml" if count == 2 else "three.toml"
    copyfile(PANEL, work/"panel.toml")
    copytree(BASELINE/"lib", work/"windows")
    copytree(INGRESS, work/"ingress")
    for name in ("fabric.xum.in", "windows.h.in", config):
        copyfile(HERE/name, work/name)
    out = work/"out"
    out.mkdir()
    # Mount original sources read-only, publish through a single writable output mount.
    box = sandbox(compiler, work)
    publish = [*box[:-1], "--bind", str(out), "/out", "/xumi"]
    call(work, *publish, "regmap", "panel.toml", "--out", "/out/banks")
    for target in ("fabric.xum", "windows.h"):
        cmd = [*publish, "expand", target + ".in", "--config", config, "-o", "/out/" + target]
        if not monitor:
            cmd.extend(("-P", "MONITOR=0"))
        if target == "fabric.xum":
            cmd.extend(LIBS)
        report = json.loads(call(work, *cmd))
        checked = json.loads(call(work, *cmd, "--check"))
        require(checked == report | {"checked": True} and report["compiled"] == (target == "fabric.xum"),
                checked)
    check_header(out, count)
    return box, publish


def simulate(work, cmd, expected, vectors, engine):
    stream = call(work, *cmd, "--engine", engine, "--sim", "vectors.jsonl").splitlines()
    summary = json.loads(stream[-1])
    require(summary == dict(engine=engine, samples=len(expected), checked=len(expected), status="ok"),
            summary)
    actual = trace(vectors.splitlines(), stream)
    for i, (got, want) in enumerate(zip(actual, expected, strict=True), 1):
        require(got == want, (i, got, want))
    return actual


def faults(work, box, publish, engine, rows):
    result = dict(rejections=reject(work, publish))
    # The reversed mask is a valid policy but violates this project's contract.
    original = (work/"three.toml").read_text()
    (work/"reversed.toml").write_text(edit(original, "3, 3, 2", "3, 3, 1"))
    call(work, *publish, "expand", "fabric.xum.in", "--config", "reversed.toml",
         "-o", "/out/reversed.xum", *LIBS)
    source = (work/"out/fabric.xum").read_text()
    swapped = edit(source, "req0_0 ? bank0.rdata", "req0_0 ? bank1.rdata")
    swapped = edit(swapped, "req0_1 ? bank1.rdata", "req0_1 ? bank0.rdata")
    (work/"out/swapped.xum").write_text(swapped)
    (work/"out/orphan.xum").write_text(edit(source, "let done0_0 = mux0.done0",
                                            "let done0_0 = mux0.done0 | m0_arvalid"))
    for name, sample, pin, want, got in (
            ("reversed", 833, "m0_rvalid", 1, 0),
            ("swapped", 4, "m0_rdata", 49, 50),
            ("orphan", 2, "m0_violation", 0, 1)):
        cmd = [*box, f"out/{name}.xum", *LIBS, "--engine", engine, "--sim", "vectors.jsonl"]
        proc = subprocess.run(cmd, cwd=work, text=True, capture_output=True, timeout=60)
        witness = f"sample {sample} phase=after signal={pin} expected={want} actual={got}"
        require(proc.returncode == 1 and "E_MISMATCH: " + witness in proc.stderr
                and len(proc.stdout.splitlines()) == sample - 1, (name, proc.stderr[:600]))
        result[name] = witness
    # Keep running after the first bad reply to check the actual unauthorized
    # target access and the read-clear side effect that would otherwise be hidden.
    plain = vectors_text(SimpleNamespace(vectors=rows[:838]), checks=False)
    (work/"inputs.jsonl").write_text(plain)
    replay = call(work, *box, "out/reversed.xum", *LIBS, "--engine", engine, "--sim", "inputs.jsonl")
    observed = trace(plain.splitlines(), replay.splitlines())
    issued = observed[832][1]
    require(issued["s2_req"] and issued["s2_owner"] == 0 and issued["s2_addr"] == 0x800C, issued)
    _, after, before = observed[835]
    require(before["s2_ack"] and not before["s2_wr"] and before["s2_rdata"] == 0xA5
            and after["s2_q_errors"] == 0, (before, after))
    result["unauthorized_clear"] = dict(sample=836, owner=0, address=issued["s2_addr"],
                                        read=before["s2_rdata"], remaining=after["s2_q_errors"])
    return result


def exercise(work, compiler, engine, count, monitor, rows, synth):
    box, publish = prepare(work, compiler, count, monitor)
    cmd = [*box, "out/fabric.xum", *LIBS]
    vectors = vectors_text(SimpleNamespace(vectors=rows))
    (work/"vectors.jsonl").write_text(vectors)
    report = {}
    if count == 3 and monitor:
        report["faults"] = faults(work, box, publish, engine, rows)
    # Recover with exactly the original design and oracle, including the hand-wired pair.
    actual = simulate(work, cmd, rows, vectors, engine)
    report["transactions"] = audit(actual, count)
    if count == 2:
        copyfile(BASELINE/"two_windows.xum", work/"two_windows.xum")
        baseline = simulate(work, [*box, "two_windows.xum", *LIBS], rows, vectors, engine)
        require(actual == baseline, "different latency or effects from the hand-wired pair")
    if synth:
        costs = hardware(work, cmd, "fabric", *ports(count, monitor), rows)
        for fmt, stats in costs.items():
            for key, limit in zip(("flops", "combinational", "depth"), LIMITS[count], strict=True):
                require(stats[key] <= limit, (count, monitor, fmt, key, stats[key], limit))
        report["hardware"] = costs
        net = json.loads((work/"generic.json").read_text())["modules"]["fabric"]
        report["gate_paths"] = structural_ports(net, {"m0_": False, "m1_": False})
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    cli.add_argument("--jit", type=Path, help="fully static LLVM build")
    cli.add_argument("--simulation-only", action="store_true")
    args = cli.parse_args()
    reports = []
    for count, monitor in ((2, True), (3, True), (3, False)):
        rows = suite(count, monitor)
        if count == 3 and monitor:
            short = vectors_text(SimpleNamespace(vectors=rows[830:846]))
            require(short == (HERE/"restricted.jsonl").read_text(), "stale denied read example")
        result = dict(windows=count, monitor=monitor, samples=len(rows), engines=[])
        for name, tool in (("interpreter", args.compiler), ("orc", args.jit)):
            if tool is None:
                continue
            with TemporaryDirectory() as tmp:
                tested = exercise(Path(tmp), tool.resolve(strict=True), name, count, monitor, rows,
                                  not args.simulation_only and name == "interpreter")
            for key, value in tested.items():
                require(result.setdefault(key, value) == value, (name, key, "different results"))
            result["engines"].append(name)
        reports.append(result)
    print(json.dumps(reports, indent=2))


if __name__ == "__main__":
    main()
