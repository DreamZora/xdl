"""Wait for an idle Linux core, then run both fixed comparisons without changing the workload."""
import argparse
import os
from pathlib import Path
from time import monotonic, sleep

from xumi_tools.coverage import require
from xumi_tools.project import encoded
from .. import FORMAL
from ..measure import run
from ..report import check, write


def ticks():
    """Count user through steal once. Treat I/O wait as unavailable, not idle."""
    result = {}
    for row in Path("/proc/stat").read_text().splitlines():
        name, *fields = row.split()
        if name.startswith("cpu") and name[3:].isdecimal():
            result[int(name[3:])] = (int(fields[3]), sum(map(int, fields[:8])))
    return result


def load(a, b, cores):
    return {str(i): dict(idle=b[i][0]-a[i][0], total=b[i][1]-a[i][1]) for i in cores}


def occupied(record):
    return 1 - record["idle"]/record["total"]


def groups(excluded):
    available = os.sched_getaffinity(0)
    physical = {}
    for cpu in sorted(ticks()):
        topology = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        key = tuple(int((topology/k).read_text()) for k in ("physical_package_id", "core_id"))
        physical.setdefault(key, []).append(cpu)
    return [cores for cores in physical.values() if set(cores) <= available and set(cores).isdisjoint(excluded)]


def select(physical, limit, timeout, *, allow_busy=False):
    require(physical, "no eligible cores")
    start = monotonic()
    prior = ticks()
    while True:
        sleep(5)
        current = ticks()
        load1 = os.getloadavg()[0]
        records = [load(prior, current, group) for group in physical]
        best = min(records, key=lambda r: max(map(occupied, r.values())))
        quiet = load1 < limit and max(map(occupied, best.values())) < .1
        deadline = monotonic()-start >= timeout
        if quiet or (deadline and allow_busy):
            return dict(pre=best, cpu=int(next(iter(best))), limit=limit, load1=load1,
                        quiet=quiet, cores=records)
        if deadline:
            raise TimeoutError("no sufficiently idle physical core")
        prior = current


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("compiler", "candidate", "out"):
        parser.add_argument("--"+key, required=True, type=Path)
    parser.add_argument("--exclude", type=int, nargs="*", default=[])
    parser.add_argument("--max-load", type=float, required=True)
    parser.add_argument("--timeout", type=int, default=1200)
    parser.add_argument("--allow-busy", action="store_true",
                        help="on timeout, retain the least busy core as a separate diagnostic run")
    args = parser.parse_args()
    control = args.out.with_name(args.out.name+"-repeat")
    baseline = args.compiler.resolve(strict=True)
    candidate = args.candidate.resolve(strict=True)
    require(not args.out.exists() and not control.exists(), "output exists")
    meta = select(groups(args.exclude), args.max_load, args.timeout, allow_busy=args.allow_busy)
    print(meta, flush=True)
    siblings = list(map(int, meta["pre"]))
    for name, destination, program in (("control", control, baseline), ("release", args.out, candidate)):
        destination.mkdir(parents=True)
        prior = ticks()
        data = run(dict(reference=baseline, candidate=program), FORMAL, meta["cpu"], destination)
        meta[name] = load(prior, ticks(), siblings)
        write(destination, data)
        meta[name+"_sha256"] = check(destination)["samples_sha256"]
    (args.out/"core.json").write_bytes(encoded(meta))


if __name__ == "__main__":
    main()
