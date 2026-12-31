"""Run the pinned synthesis, placement and routing jobs in a private snapshot."""
from collections import Counter
import json
import os
from pathlib import Path
import re
from shutil import which
import subprocess
from tempfile import TemporaryDirectory

from ..example_history import ROOT as HISTORY
from ..project_manifest.__main__ import command_for, digest, invoke, replay, snapshot
from ..project_manifest.targets import resolve
from ..stage7c import oracle, rtl, runner
from ..stage7d.measure import digest as file_hash, version
from ..syntax.verify_rtl import run
from .audit import NET, audit, clock, pinout

MANIFEST = HISTORY / "examples/stage11/xdl.toml"
SYNTH = ("read_verilog -sv uart.sv; synth_ice40 -top UartTx -device hx -json mapped.json; "
         "check -assert; write_verilog -noattr mapped.v")
PERIODS = (40, 2)


def tools(work, packages):
    device, cells, flow = [p.config for p in (packages.device, packages.primitive, packages.toolchain)]
    if (device["part"], device["speed"], device["package"], cells["mapping"], cells["device"],
            flow["placer"], flow["router"], flow["seed"]) != (
            "hx1k", "HX", "tq144", "synth_ice40", "hx", "heap", "router1", 41):
        raise ValueError("unreviewed target, options or seed")
    launcher = []
    share = Path("/usr/share")
    if os.environ.get("XUMI_ICE_ROOT"):
        # Relocated Debian packages use a compiled-in /usr/share/nextpnr.
        share = Path(os.environ["XUMI_ICE_ROOT"]).resolve(strict=True)/"share"
        launcher = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work,
                    "--ro-bind", share, "/usr/share"]
    db = share/"nextpnr"/device["chipdb"]
    model = Path(which("yosys")).resolve().parents[1]/"share/yosys"/cells["simulation"]
    if (file_hash(db) != device["chipdb_sha256"] or file_hash(model) != cells["simulation_sha256"]):
        raise ValueError("wrong timing or simulation database")
    revisions = dict(yosys=version("yosys", "-V"), nextpnr=version("nextpnr-ice40", "--version"),
                     iverilog=version("iverilog", "-V"))
    if (not revisions["yosys"].startswith(f"Yosys {flow['yosys']} ")
            or not revisions["nextpnr"].endswith(f"(Version {flow['nextpnr']})")):
        raise ValueError("different toolchain version")
    hashes = {k: file_hash(Path(which(k))) for k in ("yosys", "yosys-abc", "nextpnr-ice40",
                                                     "icepack", "iceunpack", "icebox_vlog", "iverilog", "vvp")}
    base = [*launcher, "nextpnr-ice40", "--"+device["part"], "--package", device["package"]]
    run(work, *base, "--test")
    return base, model, dict(versions=revisions, sha256=hashes)


def simulate(work, command, model):
    results = {}
    binaries = dict(sv=("uart.sv",), mapped=("mapped.v", model), decoded=("physical.v",))
    for name in ("frames", "burst", "reset"):
        case = oracle.schedule(name, 25)
        vectors = runner.vectors(case, checks=True)
        (work/"test.jsonl").write_text(vectors)
        trace = invoke(work, command, "--sim", "test.jsonl")
        case.verify(runner.trace(trace.decode(), len(case.inputs), len(case.inputs)))
        rtl.prepare(work, case.inputs)
        for kind, sources in binaries.items():
            run(work, "iverilog", "-g2012", "-s", "tb", "-o", kind, *sources, "tb.sv")
            case.verify(rtl.parse_trace(run(work, "vvp", kind), len(case.inputs)))
        results[name] = dict(samples=len(case.inputs), counts=case.counts, vectors=digest(vectors))
    return results


def unpack(work):
    run(work, "icepack", "uart.asc", "uart.bin")
    run(work, "iceunpack", "uart.bin", "decode.asc")
    args = ["env", "PYTHONHASHSEED=0", "icebox_vlog", "-d", "tq144", "-p", "uart.pcf",
            "-c", "-n", "UartTx", "decode.asc"]
    decoded = run(work, *args)
    strict = subprocess.run([*args[:3], "-D", *args[3:]], cwd=work, timeout=30,
                            text=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    missing = sorted(re.findall(r"  (n\d+) has 0 drivers", strict.stderr))
    carry = re.findall(r"^assign (n\d+)\s+= /\* CARRY ", decoded, re.M)
    if strict.returncode and (len(missing) != 5 or not set(missing) <= set(carry)
                              or "Single-driver-check failed for 5 nets" not in strict.stderr):
        raise ValueError(strict.stderr[-400:])
    (work/"decoded.v").write_text(decoded)
    # icebox_vlog emits separate reg and output declarations for tx.
    run(work, "yosys", "-qp", "read_verilog decoded.v; hierarchy -check -top UartTx; "
        "proc; check -assert; write_verilog -noattr physical.v")
    return dict(asc=file_hash(work/"uart.asc"), binary=file_hash(work/"uart.bin"),
                decoded=file_hash(work/"decoded.v"), carry_warnings=missing)


def implement(work, base, flow, hz, routed):
    args = ["--pcf", "uart.pcf", "--json", "mapped.json", "--seed", str(flow["seed"]),
            "--placer", flow["placer"], "--router", flow["router"], "--freq", str(hz/1e6),
            "--report", "timing.json", "--detailed-timing-report", "--write", "physical.json",
            "--sdf", "delay.sdf", *(["--asc", "uart.asc"] if routed else ["--no-route"])]
    for path in ("timing.json", "physical.json", "delay.sdf", "uart.asc"):
        (work/path).unlink(missing_ok=True)
    p = subprocess.run([*base, *args], cwd=work, text=True, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=60)
    frequencies = re.findall(r"Max frequency for clock '([^']+)': ([.\d]+) MHz "
                             r"\((PASS|FAIL) at ([.\d]+) MHz\)", p.stdout)
    if (len(frequencies) != 1 + int(routed) or any(n != NET for n, *_ in frequencies)
            or any("ERROR:" in line and "Max frequency" not in line for line in p.stdout.splitlines())):
        raise ValueError(p.stdout[-1200:])
    selection = dict(re.findall(r"constrained '([^']+)' to bel '([^']+)'", p.stdout))
    run_data = dict(command=args, exit=p.returncode,
                    clock_log=[[float(f), s, float(t)] for _, f, s, t in frequencies],
                    design=json.loads((work/"physical.json").read_bytes())["modules"]["top"],
                    report=json.loads((work/"timing.json").read_bytes()), sdf=(work/"delay.sdf").read_text())
    if routed:
        run_data["bitstream"] = unpack(work)
    return selection, run_data


def build(work, manifest, compiler):
    packages = resolve(work/"xdl.toml")
    flow = packages.toolchain.config
    base, model, identities = tools(work, packages)
    pcf = packages.toolchain.files["pcf"].read_text()
    pinout(pcf)
    if manifest["params"] != {"DIV": 25}:
        raise ValueError("wrong divider")
    command = command_for(compiler, manifest)
    context = dict(tools=identities, manifest=manifest, pcf=pcf,
                   sources={k: (work/k).read_text() for k in [manifest["source"], *manifest["libs"]]},
                   replay=replay(work, manifest, compiler), scenes={})
    original = (work/"uart.xdlt").read_text()
    for period in PERIODS:
        text = original.replace("40ns", f"{period}ns")
        (work/"uart.xdlt").write_text(text)
        sv = invoke(work, command, "--emit", "sv").decode()
        scene = dict(timing=json.loads(invoke(work, command, "--emit", "timing")),
                     map=json.loads(invoke(work, command, "--emit", "map")), constraint=text)
        hz = clock(scene["timing"])
        if hz * period != 10**9:
            raise ValueError("clock edit failed")
        if period == 40:
            context["sv"] = sv
            (work/"uart.sv").write_text(sv)
            run(work, "yosys", "-qp", SYNTH)
            mapped = json.loads((work/"mapped.json").read_bytes())["modules"]["UartTx"]
            context["mapped"] = dict(types=dict(Counter(c["type"] for c in mapped["cells"].values())),
                                     sha256=file_hash(work/"mapped.json"))
        elif context["sv"] != sv:
            raise ValueError("timing-only edit changed UART RTL")
        if period != 40:
            try:
                invoke(work, command, "--verify-map", "map.json")
            except ValueError as e:
                if "E_STALE_MAP" not in str(e):
                    raise
                scene["previous_map"] = "E_STALE_MAP"
            else:
                raise ValueError("timing edit left the old map valid")
        (work/"map.json").write_text(json.dumps(scene["map"]))
        invoke(work, command, "--verify-map", "map.json", "--verify-sv", "uart.sv")
        for stage in ("L2", "L3"):
            bels, evidence = implement(work, base, flow, hz, stage == "L3")
            if context.setdefault("bels", bels) != bels or file_hash(work/"mapped.json") != context["mapped"]["sha256"]:
                raise ValueError("pin or netlist drift")
            scene[stage] = evidence
            if audit(evidence, scene, context, stage == "L3")["status"] != ("PASS" if period == 40 else "FAIL"):
                raise ValueError("unexpected timing result")
        context["scenes"][str(period)] = scene
        if period == 40:
            context["simulations"] = simulate(work, command, model)
    if file_hash(compiler) != context["replay"]["compiler"]["sha256"]:
        raise ValueError("compiler changed")
    return context


def measure(compiler):
    with TemporaryDirectory(prefix="xumi-ice40-") as tmp:
        work, inputs = snapshot(MANIFEST, Path(tmp))
        result = build(work, inputs, compiler.resolve(strict=True))
        # Only the Yosys library prefix in generated src attributes is machine specific.
        root = Path(which("yosys")).resolve().parent
        return json.loads(json.dumps(result).replace(str(root)+"/../share/yosys/", "$YOSYS/"))
