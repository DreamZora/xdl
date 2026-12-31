"""Replay the two-stage native MCU on the three R5 fabrics before and after synthesis."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...r5.hardware import BUSES, PROFILES, TARGETS
from ...r5.hardware.report import check_return_delta
from ...stage7d.measure import digest, version
from .report import ARCHIVE, R5, inputs, review
from .runner import verify


def run(compiler, names, targets, jobs):
    tools = dict(compiler_sha256=digest(compiler), yosys=version("yosys", "-V"),
                 iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"))
    base = digest(R5)
    projects, costs, vectors = {n: {} for n in names}, {n: {} for n in names}, {}
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        work = {pool.submit(verify, compiler, n, t): (n, t) for n in names for t in targets}
        for item in as_completed(work):
            name, target = work[item]
            try:
                stimulus, result, cost = item.result()
                if vectors.setdefault(name, stimulus) != stimulus:
                    raise ValueError("different stimulus across targets")
            except Exception as exc:
                for pending in work:
                    pending.cancel()
                raise RuntimeError(f"{name} {target}: {exc}") from exc
            projects[name][target] = result
            costs[name][target] = cost
            print(name, target, "raw + mapped PASS", result["mapped"],
                  "depth", result["logic"]["depth"], flush=True)
    check_return_delta(projects)
    if digest(compiler) != tools["compiler_sha256"] or digest(R5) != base:
        raise ValueError("compiler or baseline changed during replay")
    return dict(projects=projects, tools=tools, r5_sha256=base), vectors, costs


def finalize(report, vectors):
    """Run the architectural checks once per stimulus shared by four exports."""
    from ..system import prepare
    report["inputs"] = {}
    for name, expected in vectors.items():
        bus, profile = name.split("/")
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            case = prepare(work, bus, profile)
            record = inputs(work, bus, case)
            if record["vectors_sha256"] != expected:
                raise ValueError(f"{name}: reference differs from hardware replay")
            report["inputs"][name] = record
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path)
    parser.add_argument("--bus", choices=BUSES)
    parser.add_argument("--profile", choices=PROFILES)
    parser.add_argument("--target", choices=TARGETS)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--cost", type=Path)
    parser.add_argument("--check", type=Path, const=ARCHIVE, nargs="?",
                        help="validate a complete report offline, add --compiler to repeat exports")
    args = parser.parse_args()
    if args.check:
        if args.bus or args.profile or args.target or args.json or args.cost:
            parser.error("--check needs a complete report only")
        compiler = args.compiler.resolve(strict=True) if args.compiler else None
        print(json.dumps(review(json.loads(args.check.read_text()), compiler), sort_keys=True))
        return
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if args.json and args.cost and args.json.resolve() == args.cost.resolve():
        parser.error("--json and --cost need different paths")
    compiler = (args.compiler or Path("target/release/xumi")).resolve(strict=True)
    names = [f"{b}/{p}" for b in BUSES for p in PROFILES
             if args.bus in (None, b) and args.profile in (None, p)]
    report, vectors, costs = run(compiler, names, [args.target] if args.target else TARGETS, args.jobs)
    finalize(report, vectors)
    for path, payload in ((args.json, report), (args.cost, costs)):
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
