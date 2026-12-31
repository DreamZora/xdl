"""Run the two logging programs live on each R6b system, comparing to the same bus in R5."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import r5
from ..r5 import ahb, paired, system as old
from ..r5.__main__ import PROFILES, summary
from ..r5.hardware import BUSES, prepare as previous
from ..stage7a.runner import invoke
from ..stage7d.measure import digest, version
from ..stage8b.system.runner import structure
from .system import audit, prepare

ARCHIVE = Path(__file__).with_name("results.json")


def relation(reference, actual, *, direct, physical, retry_body):
    if not direct:
        r5.compare(reference, actual)
        return dict(equal=True)
    # A second early poll is observable even with identical exit, RAM and TX.
    first, count = (80, 12) if physical else (78, 10)
    i = first-1
    try:
        r5.compare(reference, actual)
    except ValueError as exc:
        if not str(exc).startswith(f"event {first}:"):
            raise
    else:
        raise ValueError("missing latency-dependent retry")
    want, got = reference.events[i], actual.events[i]
    retry = actual.events[i+count]
    if (want.key() != ("apb", ("R", 0x1074, 0, 3, 0, None))
            or got.key() != ("apb", ("R", 0x1074, 0, 2, 0, None))
            or (want.sample, got.sample, retry.sample) != (285, 202, 234)):
        raise ValueError("unexpected PENDING divergence")
    extra = actual.events[i:i+count]
    expected = [(e["kind"], tuple(e["payload"])) for e in retry_body]
    if physical:
        # The taken BNE and the jump back each drain one sequential word.
        for index, offset in ((5, 0x74), (10, 0x84)):
            word = int.from_bytes(reference.rom[offset:offset+4], "little")
            expected.insert(index, ("transfer", ("F", 0x80000000+offset, 0, word, 0)))
    if ([e.key() for e in extra] != expected
            or [e.key() for e in reference.events[i:]] != [e.key() for e in actual.events[i+count:]]
            or (actual.tx, actual.rom, actual.ram) != (reference.tx, reference.rom, reference.ram)):
        raise ValueError("wrong retry or changed suffix")
    return dict(equal=False, first=first, expected=asdict(want), actual=asdict(got),
                extra=[asdict(e) for e in extra], retry=asdict(retry))


def baseline(bus, profile, record):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        case = previous(work, bus, profile)
        trace = (r5.native(case.rows, case.samples) if bus == "axi"
                 else old.audit(case, case.rows)[0])
        if (summary(trace) != record["events"] or case.samples != record["samples"]
                or digest(work/"vectors.jsonl") != record["vectors_sha256"]):
            raise ValueError(f"changed R5 input {profile}/{bus}")
        return trace


def replay(work, case, compiler, orc):
    if not compiler:
        return case.rows, {}
    cmd = [compiler, *case.args]
    extra = dict(bindings=structure(work, cmd, case))
    if orc:
        proc = invoke(work, [orc, *case.args], "--sim", "vectors.jsonl", "--engine", "orc")
        marker = "E_TARGET: LLVM ORC does not support memory cells"
        if proc.returncode != 1 or proc.stdout or marker not in proc.stderr:
            raise ValueError(f"unexpected ORC result {proc.stderr[:300]}")
        extra["orc_rejection"] = proc.stderr.strip()
    return paired.live(work, cmd, case), extra


def run(profile, compiler=None, *, rebuild=False, orc=None):
    records = json.loads(paired.RESULTS.read_bytes())["projects"][profile]
    retry_body = records["direct"]["versus_axi"]["extra"]
    results = {}
    for bus, mode in zip(BUSES, paired.MODES, strict=True):
        record = records[mode]
        old_trace = baseline(bus, profile, record)
        with TemporaryDirectory(prefix="xumi-r6b-") as tmp:
            work = Path(tmp)
            case = prepare(work, bus, profile, rebuild=rebuild)
            if bus == "axi":
                shared = paired.manifest(work)
            elif paired.manifest(work) != shared:
                raise ValueError("different firmware, devices, core, windows or images")
            rows, report = replay(work, case, compiler, orc)
            useful, checks = audit(case, rows)
            r5.compare(old_trace, useful)
            body = rows[:case.samples]
            if bus == "axi":
                done, stores = r5.axi(body), r5.axi_stores(body)
            else:
                done, stores = ahb.decode(body)
            raw = r5.capture(body, done, stores, rom=useful.rom, ram=useful.ram)
            if bus == "axi":
                physical_ref, effective_ref = raw, useful
            direct = bus == "fast"
            report.update(samples=case.samples, scan=len(rows)-case.samples, r5_samples=record["samples"],
                          manifest_sha256=digest(work/"project.json"), vectors_sha256=digest(work/"vectors.jsonl"),
                          firmware_sha256=case.record["firmware"]["image_sha256"],
                          physical=summary(raw), effective=summary(useful), checks=checks,
                          physical_vs_axi=relation(physical_ref, raw, direct=direct, physical=True,
                                                   retry_body=retry_body),
                          effective_vs_axi=relation(effective_ref, useful, direct=direct, physical=False,
                                                    retry_body=retry_body))
            results[bus] = report
    return results


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path, help="require explicit rejection for boards with memories")
    cli.add_argument("--quick", action="store_true", help="use reviewed bytes instead of rebuilding the ELF")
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
        for bus, stat in projects[profile].items():
            print(profile, bus, stat["r5_samples"], "->", stat["samples"], "cycles,",
                  stat["checks"]["overlap"], "overlaps,", len(stat["checks"]["discarded"]),
                  "discarded, same useful events as R5", flush=True)
    if digest(compiler) != tools["xumi_sha256"] or (orc and digest(orc) != tools["orc_sha256"]):
        raise ValueError("compiler changed during replay")
    report = dict(projects=projects, tools=tools, rebuilt=not args.quick, engine="interpreter",
                  r5_sha256=digest(paired.RESULTS))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
