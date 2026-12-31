"""Run both native interconnects interactively and retain the first latency divergence."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..axi_lite.live import _finish, replay
from ..interrupts.system import Environment
from ..rv32.core.live import observe
from ..stage7a.runner import invoke
from ..stage7d.measure import digest, version
from ..stage8b import system as original
from ..stage8b.system import audit as axi_audit
from ..stage8b.system.runner import structure
from . import compare, native, system
from .__main__ import ARCHIVE, PROFILES, summary

MODES = ("axi", "registered", "direct")
RESULTS = Path(__file__).with_name("paired.json")


def live(work, command, case):
    """Only the observed DUT can schedule a future UART frame or GPIO edge."""
    def exchange(process, engine):
        world = Environment(case.reference.rom, case.reference.io_base)
        locations = {pin: f"NativeMcu.{pin}" for pin in case.ports.outputs}
        rows = []
        for n, (expected, post, pre) in enumerate(case.rows, 1):
            pins = expected
            if n <= case.samples:
                board = world.inputs(n)
                pins = {p: board[p] for p in expected if p not in original.SCAN}
                pins.update(scan=0, scan_addr=0)
                if pins != expected:
                    raise ValueError(f"sample {n}: stimulus differs from reference")
            process.stdin.write(json.dumps(dict(inputs=pins)) + "\n")
            process.stdin.flush()
            actual = observe(process.stdout.readline(), n, pre, post, engine, locations)
            before, after = actual["before"], actual["after"]
            rows.append((pins, after, before))
            if n <= case.samples:
                world.step(n, after, before)
        _finish(process, engine, len(rows))
        if world.memory.reply or world.memory.ram != case.reference.final:
            raise ValueError("missing response or unexpected memory effect")
        return rows

    return replay(work, command, "interpreter", exchange)


def relation(baseline, candidate, direct):
    """A different program path is observable. Keep both raw ordered digests."""
    if not direct:
        compare(baseline, candidate)
        return dict(equal=True)
    try:
        compare(baseline, candidate)
    except ValueError as exc:
        if not str(exc).startswith("event 78:"):
            raise
    else:
        raise ValueError("direct path did not exhibit the extra poll")
    old, new = baseline.events, candidate.events
    poll, early, retry = old[77], new[77], new[87]
    if (poll.key() != ("apb", ("R", 0x1074, 0, 3, 0, None)) or retry.key() != poll.key()
            or early.key() != ("apb", ("R", 0x1074, 0, 2, 0, None))
            or (poll.sample, early.sample, retry.sample) != (358, 279, 314)):
        raise ValueError("unexpected PENDING divergence")
    left, right = old[81], new[81]
    if (left.kind != "commit" or right.kind != "commit" or left.payload[:2] != right.payload[:2]
            or left.payload[0] != 0x80000070
            or (left.payload[2], right.payload[2]) != (0x80000074, 0x8000007c)):
        raise ValueError("wrong retry branch")
    # Inspect all extra events, then check that the remainder really rejoins.
    # This never changes the result of the strict comparator above.
    extra = new[77:87]
    commits = [e.payload[0] for e in extra if e.kind == "commit"]
    if ([e.kind for e in extra] != ["apb", "transfer", "commit", "transfer", "commit",
                                    "transfer", "commit", "transfer", "commit", "transfer"]
            or commits != [0x8000006c, 0x80000070, 0x8000007c, 0x80000080]
            or [e.key() for e in old[77:]] != [e.key() for e in new[87:]]):
        raise ValueError("unexpected retry body or divergent suffix")
    if (candidate.tx, candidate.rom, candidate.ram) != (baseline.tx, baseline.rom, baseline.ram):
        raise ValueError("direct return changed terminal effects")
    return dict(equal=False, first=78, expected=asdict(poll), actual=asdict(early),
                branch=dict(event=82, pc=left.payload[0], expected=left.payload[2], actual=right.payload[2]),
                extra=[asdict(e) for e in extra], rejoin=dict(axi=78, direct=88))


def manifest(work):
    config = json.loads((work/"project.json").read_bytes())
    pins = ("apb", "windows", "clock", "reset", "firmware")
    keep = {p.name: digest(p) for p in work.glob("*.xdl")
            if p.stem not in {"NativeMcu", "Mcu", "CoreFabric", "CoreAxi", "AxiBridge", "BusGrant",
                              "Fabric", "CoreAhb", "AhbBridge", "AhbFabric"}}
    for item in ("addresses.h", *original.IMAGES.values()):
        keep[item] = digest(work/item)
    return {k: config[k] for k in pins}, keep


def run(profile, compiler=None, *, rebuild=False, orc=None):
    archived = json.loads(ARCHIVE.read_bytes())["projects"][profile]
    results = {}
    for mode in MODES:
        with TemporaryDirectory(prefix="xumi-r5-pair-") as tmp:
            work = Path(tmp)
            if mode == "axi":
                case = original.prepare(work, "r6a2", profile, rebuild=rebuild)
                common = manifest(work)
            else:
                case = system.prepare(work, profile, rebuild=rebuild, fast=mode == "direct")
                if common != manifest(work):
                    raise ValueError("changed sources, firmware, address map or images")
            rows = case.rows
            result = dict(samples=case.samples, scan=len(rows)-case.samples,
                          manifest_sha256=digest(work/"project.json"),
                          vectors_sha256=digest(work/"vectors.jsonl"))
            if compiler:
                command = [compiler, *case.args]
                bindings = structure(work, command, case)
                result["bindings"] = bindings
                rows = live(work, command, case)
            if orc:
                proc = invoke(work, [orc, *case.args], "--sim", "vectors.jsonl", "--engine", "orc")
                marker = "E_TARGET: LLVM ORC does not support memory cells"
                if proc.returncode != 1 or proc.stdout or marker not in proc.stderr:
                    raise ValueError(f"unexpected ORC result {proc.stderr[:300]}")
                result["orc_rejection"] = proc.stderr.strip()
            if mode == "axi":
                result["checks"] = axi_audit.check(case, rows)
                baseline = native(rows, case.samples)
                trace = baseline
                if (summary(trace) != archived["events"]
                        or result["manifest_sha256"] != archived["original_manifest_sha256"]
                        or result["vectors_sha256"] != archived["inputs"]["vectors_sha256"]):
                    raise ValueError("R5.1 baseline changed")
            else:
                trace, checks = system.audit(case, rows)
                result["checks"] = checks
                result["versus_axi"] = relation(baseline, trace, mode == "direct")
            result["events"] = summary(trace)
            results[mode] = result
    return results


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path, help="confirm the expected memory rejection")
    cli.add_argument("--quick", action="store_true", help="use the original reviewed machine words")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True) if args.orc else None
    tools = dict(xumi=version(compiler, "--version"), xumi_sha256=digest(compiler))
    if orc:
        tools["orc_sha256"] = digest(orc)
    projects = {}
    for profile in PROFILES:
        projects[profile] = run(profile, compiler, rebuild=not args.quick, orc=orc)
        for name, result in projects[profile].items():
            print(profile, name, result["samples"], "cycles", result["events"]["counts"],
                  "expected divergence at event 78" if name == "direct" else "PASS", flush=True)
    if digest(compiler) != tools["xumi_sha256"] or (orc and digest(orc) != tools["orc_sha256"]):
        raise ValueError("compiler changed during replay")
    report = dict(projects=projects, tools=tools, rebuilt=not args.quick, engine="interpreter")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
