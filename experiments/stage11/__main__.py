"""Generate or independently check the UART placement and route archive."""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .audit import audit, clock
from .flow import MANIFEST, PERIODS, measure
from ..project_manifest.__main__ import digest, snapshot
from ..stage7c import oracle, runner

HERE = Path(__file__).parent


def check_scene(c, period):
    scene = c["scenes"][str(period)]
    mapping = scene["map"]
    timing = scene["timing"]
    hashes = {name: sha256(s.encode()).hexdigest() for name, s in c["sources"].items()}
    xumit = (MANIFEST.parent/"uart.xdlt").read_text().replace("40ns", f"{period}ns")
    if (mapping["sources"] != hashes or mapping["timing"] != timing or scene["constraint"] != xumit
            or mapping["timing_files"] != [dict(file="uart.xdlt", sha256=sha256(xumit.encode()).hexdigest())]
            or mapping["outputs"]["sv"]["sha256"] != sha256(c["sv"].encode()).hexdigest()
            or any(c["manifest"]["sha256"][n] != h for n, h in hashes.items())):
        raise ValueError("wrong source, RTL or timing map")
    hz = clock(timing)
    if (hz * period != 10**9 or timing["unconstrained_clocks"] or timing["exceptions"]
            or timing["unconstrained_io"] != ["rst", "valid_in", "data_in", "ready_in", "tx"]):
        raise ValueError("unexpected clock or coverage")
    out = dict(hz=hz, constraint=xumit.strip(), bitstream=scene["L3"]["bitstream"])
    for stage in ("L2", "L3"):
        run = scene[stage]
        args = run["command"]
        if (args[args.index("--seed")+1] != "41" or float(args[args.index("--freq")+1]) != hz/1e6
                or ("--no-route" in args) != (stage == "L2")):
            raise ValueError("unexpected placement or routing command")
        out[stage] = audit(run, scene, c, stage == "L3")
        if out[stage]["status"] != ("PASS" if period == 40 else "FAIL"):
            raise ValueError("unexpected timing verdict")
        delta = out[stage]
        delta["log_period_ps_rounded"] = round(1e6/delta["log_mhz"])
    return out


def summarize(c):
    with TemporaryDirectory() as tmp:
        _, inputs = snapshot(MANIFEST, Path(tmp))
    if (c["manifest"] != inputs or c["pcf"] != (MANIFEST.parent/"uart.pcf").read_text()
            or set(c["sources"]) != {inputs["source"], *inputs["libs"]}):
        raise ValueError("stale project, target model or pin selection")
    if c["scenes"]["2"]["previous_map"] != "E_STALE_MAP":
        raise ValueError("missing stale timing test")
    scenes = {str(period): check_scene(c, period) for period in PERIODS}
    for name in ("frames", "burst", "reset"):
        test = oracle.schedule(name, 25)
        if c["simulations"][name] != dict(samples=len(test.inputs), counts=test.counts,
                                          vectors=digest(runner.vectors(test, checks=True))):
            raise ValueError("unexpected simulation vectors")
    return dict(schema=1, digests=inputs["digests"], compiler=c["replay"]["compiler"],
                tools=c["tools"], target=inputs["target"]["selected"], mapped=c["mapped"],
                simulations=c["simulations"], bels=c["bels"], periods_ns=scenes,
                unconstrained_io=c["scenes"]["40"]["timing"]["unconstrained_io"],
                missing=["hold", "external IO budgets", "multiple PVT corners", "board measurements"])


def write(c, directory):
    result = summarize(c)
    data = json.dumps(c, separators=(",", ":"), sort_keys=True).encode()
    result["evidence_sha256"] = sha256(data).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    (directory/"evidence.json.gz").write_bytes(gzip.compress(data, mtime=0))
    (directory/"results.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    return result


def verify(directory):
    data = gzip.decompress((directory/"evidence.json.gz").read_bytes())
    result = summarize(json.loads(data))
    result["evidence_sha256"] = sha256(data).hexdigest()
    if result != json.loads((directory/"results.json").read_text()):
        raise ValueError("archived summary differs from recomputed paths or inputs")
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--out", type=Path, default=Path("target/stage11"))
    cli.add_argument("--check", nargs="?", type=Path, const=HERE)
    args = cli.parse_args()
    if args.check is None:
        write(measure(args.compiler), args.out)
    result = verify(args.check or args.out)
    for period, scene in result["periods_ns"].items():
        for name in ("L2", "L3"):
            p = scene[name]
            print(f"{period} ns {name} {p['status']} slack {p['slack_ps']:+} ps")


if __name__ == "__main__":
    main()
