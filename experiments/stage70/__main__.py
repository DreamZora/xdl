"""Rebuild both full-word mappings, then verify masked updates and real pin faults."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from xdl_tools.coverage import decode, require
from xdl_tools.project.manifest import digest, encoded
from xdl_tools.replay.writes import compare_masked_writes
from ..stage60ram import HERE as FORWARD, MODEL
from ..stage60ram.__main__ import baseline
from ..stage68 import HERE as BOTH, LATENCY, combine, reference
from . import CASES, FULL, HERE, schedule
from .physical import simulate


def samples(folder, kind, name, archived):
    """Read the real probe calendar using the archived 68a/68b log formats."""
    if kind == "soft":
        path = folder/(name+".log")
        require(digest(path) == archived["log"], "unbound register trace")
        count = 0
        for line in path.read_text().splitlines():
            if line.startswith("q "):
                yield count
            else:
                count += 1
                require(int(line.split()[0]) == count, "out-of-order register trace")
    else:
        path = folder/(name+".txt")
        require(digest(path) == archived["trace_sha256"], "unbound RAM trace")
        previous = "0"
        for count, line in enumerate(path.read_text().splitlines(), 1):
            number, _, _, ports, _, _ = line.split()
            require(int(number) == count, "out-of-order RAM trace")
            # 68b captures RCLK, WCLK, then all the data pins.
            if previous == "0" and ports[1] == "1":
                yield count
            previous = ports[1]
    require(count == 21248, "missing events")


def full_words(previous, compiler, rebuild):
    folders = {k: previous/k for k in LATENCY}
    if rebuild:
        for k, folder in folders.items():
            subprocess.run([sys.executable, "-m", "experiments.stage68"+k, "--compiler", compiler,
                            "--out", folder, "--compare"], check=True, timeout=300)
    old = combine(folders)
    require(old == decode((BOTH/"results.json").read_bytes()), "stage 68 changed")
    ref = reference()
    accepted = [[*r, FULL] for r in ref["accepted"]]
    result = {}
    for k, folder in folders.items():
        mapping = folder/("map" if k == "hard" else "gates")/"report.json"
        require(decode(mapping.read_bytes())["tools"]["compiler"] == digest(compiler),
                f"wrong stage 68 compiler for {k}")
        book = decode((folder/"ledger.json").read_bytes())
        archive = decode((folder/"results.json").read_bytes())
        result[k] = {}
        for name, row in book["runs"].items():
            observed = [[*r, FULL] for r in row["writes"]]
            check = compare_masked_writes(ref["edges"], accepted, observed, latency=LATENCY[k],
                                         depth=256, width=16,
                                         sampled_edges=samples(folder, k, name, archive["runs"][name]))
            prior = old["configurations"][k]["runs"][name]
            require(all(check[key] == prior[key] for key in ("status", "observed", "accepted", "differences"))
                    and (check["first"] or {}).get("event") == (prior["first"] or {}).get("event"),
                    f"different full-word verdict {k} {name}")
            result[k][name] = check
    return result


def masked(work, compiler):
    model = Path(os.environ["XDL_ICE_ROOT"]).resolve()/"share/yosys/ice40/cells_sim.v"
    require(digest(model) == MODEL, "wrong iCE40 digital model")
    evidence, _ = baseline(work, compiler)
    old = decode((FORWARD/"results.json").read_bytes())
    require(all(old[k] == v for k, v in evidence.items()), "changed stage 60 RAM or reference")
    workload, edges, accepted, proof = schedule()
    (work/"accepted.json").write_bytes(encoded(accepted))
    # Keep every variant in its own directory and simulator process.
    with ProcessPoolExecutor(max_workers=3) as pool:
        pending = {k: pool.submit(simulate, work, workload, edges, accepted, model, k) for k in CASES}
        cases = {k: job.result() for k, job in pending.items()}
    nominal = cases["normal"]
    for key in ("same_value", "repeat"):
        require(cases[key]["outputs_sha256"] == nominal["outputs_sha256"], "unexpected visible update")
    swap = old["cases"]["MASK"]
    require(swap["mismatches"] == cases["swap"]["counts"]["output_errors"]
            and swap["first"]["event"] == cases["swap"]["first_output"]["event"],
            "different physical mask-swap fault")
    # Discard the last real edge. No write is due there, so a command-only
    # comparison would still accept this capture.
    truncated = (work/"normal/trace.txt").read_text().splitlines()[:-1]
    observed = decode((work/"normal/writes.json").read_bytes())
    try:
        compare_masked_writes(edges, accepted, observed, latency=1, depth=256, width=16,
                              sampled_edges=[3*int(line.split()[4])-1 for line in truncated])
    except ValueError as error:
        rejection = str(error)
        require("sample 9546: expected 28637, got None" in rejection, rejection)
    else:
        raise ValueError("truncation escaped")
    return dict(model=MODEL, monitor=digest(HERE/"monitor.sv"), masks=proof, truncated=rejection,
                events=evidence["inputs"]["events.jsonl"], mapped=evidence["artifacts"]["mapped.v"], runs=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--previous", type=Path, help="reuse matching stage 68 soft and hard logs")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    out, compiler = args.out.resolve(), args.compiler.resolve(strict=True)
    out.mkdir(parents=True, exist_ok=True)
    require(not any(out.iterdir()), "output must be empty")
    tools = {k: digest(shutil.which(k)) for k in ("iverilog", "vvp", "yosys")}
    original = digest(compiler)
    paired = full_words(args.previous or out/"previous", compiler, args.previous is None)
    target = out/"forward"
    target.mkdir()
    result = dict(compiler=original, tools=tools, paired=paired, forward=masked(target, compiler))
    require(digest(compiler) == original and all(digest(shutil.which(k)) == v for k, v in tools.items()),
            "changed executable")
    (out/"results.json").write_bytes(encoded(result))
    if args.compare:
        old = json.loads((HERE/"results.json").read_bytes())
        require(result == dict(old, compiler=original), "changed stage 70 results")
    print("70 full-word regressions matched and forward RAM write differences",
          {k: v["check"]["differences"] for k, v in result["forward"]["runs"].items()})


if __name__ == "__main__":
    main()
