"""Rebuild R8 on an explicitly selected compiler in a fresh evidence directory."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import tarfile

from . import audit, digest, load, require, save
from .driver import identity, run
from .evidence import devices, inputs, validate


def collect(work, compiler, quick=False):
    short = load(work / "short/results.json")
    require(short["compiler"] == compiler, "wrong firmware test compiler")
    if quick:
        return dict(short=short)
    machine = load(work / "machine/results.json")
    r8 = load(work / "machine/r8.json")
    cases = r8["cases"]
    require(machine["compiler"] == compiler and short["control"] == r8["control"]
            and all(case["memory"]["rom_sha256"] == short["code"] for case in cases.values()),
            "different candidate, firmware or controller")
    ecp = audit.ecp5(work / "ecp", compiler, short["images"])
    hx = audit.ice40(work / "ice", compiler)
    hw = audit.hardware(work / "hardware", compiler, ecp["rtl"], cases["handoff"]["pins"])
    require(machine["measurements"]["handoff"]["expanded"] == ecp["expanded"]
            and digest(work / "hardware/project.json") == ecp["project"], "different deployed R8")
    fw = {k: {name: case[name] for name in ("memory", "firmware", "uart")} for k, case in cases.items()}
    return dict(short=short, machine=machine, firmware=fw, hardware=hw, ice=hx, ecp=ecp,
                rejected=[x for x in r8["edits"] if "rejected" in x],
                unsupported=r8["engines"], edits=len(r8["edits"]))


def receipt(report, compiler):
    data = load(report)
    package = report.parent / "xumi-linux-x86_64.tar.gz"
    require(data["compiler"] == compiler and data["sha256"] == digest(package),
            "different package or compiler")
    with tarfile.open(package) as archive:
        files = [f for f in archive.getmembers() if f.name == "xumi"]
        require(len(files) == 1 and files[0].isfile()
                and sha256(archive.extractfile(files[0]).read()).hexdigest() == compiler,
                "compiler is not the packaged xumi")
    return {key: data[key] for key in ("commit", "compiler", "channel", "sha256", "version")}


def finish(work, program, *, quick=False, development=False, report=None):
    binary = identity(program, development)
    invocation = load(work / "invocation.json")
    require(binary == invocation["program"], "different execution identity")
    costs = load(work / "costs.json")
    jobs = {"short"} if quick else {"short", "machine", "ecp", "ice", "hardware"}
    require(set(costs) == jobs and all(load(work / (name+".json"))["status"] == 0 for name in jobs),
            "incomplete run")
    evidence = collect(work, binary["sha256"], quick)
    records = [f"{name}/results.json" for name in costs]
    if not quick:
        records.append("machine/r8.json")
    result = dict(binary=binary, quick=quick, costs=costs, **evidence, references=inputs(),
                  harness=invocation["harness"],
                  reports={key: digest(work / key) for key in records})
    if not quick:
        result["provenance"] = devices(work, invocation)
    if report:
        require(not development, "development run cannot qualify package")
        result["package"] = receipt(report, binary["sha256"])
    validate(result)
    save(work / "results.json", result)
    print(binary["sha256"], "short" if quick else "full", work / "results.json")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--ecp-root", type=Path, default=Path(os.environ.get("XUMI_ECP_ROOT", "/usr")))
    cli.add_argument("--report", type=Path, help="optional package report to bind to this run")
    cli.add_argument("--sha256", help="expected xumi SHA-256")
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--development", action="store_true", help="non-release run, permit dynamic tool")
    args = cli.parse_args()
    program, work = args.compiler.resolve(strict=True), args.out.resolve()
    inputs()
    require(args.sha256 is None or digest(program) == args.sha256, "wrong candidate digest")
    if args.report:
        require(not args.development, "development run cannot qualify package")
        receipt(args.report, digest(program))
    run(work, program, args.ecp_root, args.quick, args.development)
    finish(work, program, quick=args.quick, development=args.development, report=args.report)


if __name__ == "__main__":
    main()
