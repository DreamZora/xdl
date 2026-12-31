"""Rebuild the 64e gate-level mapping and inspect all 4096 memory registers."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest, encoded
from ..evidence import read_json
from ..ram_evidence import RAM_1_1_0
from ..stage52mapping.__main__ import portable_digests
from ..stage60ram import MODEL
from ..stage64ram.__main__ import CELLS, DESIGN, DUT, host, run
from ..stage66replay import stimulus, word
from . import HERE, NAMES, bench, canonical, commands, identify, input_hash, instrument
from .audit import trace


def prepare(out, compiler):
    ref = read_json(RAM_1_1_0, "experiments/stage64ram/results.json")["maps"]["gates"]
    model = Path(os.environ["XUMI_ICE_ROOT"]).resolve()/"share/yosys/ice40/cells_sim.v"
    require(digest(model) == MODEL, "wrong iCE40 model")
    ext = host(out, Path("extensions/ice40/ram"), compiler)
    target = out/"gates"
    mapped = json.loads(run(*ext, "ice40.ram:map", "--", *DESIGN, "--compiler", compiler,
                            "--logic", "--out", target))
    require(mapped["backend"] == "gates" and mapped["cells"] == CELLS["gates"]
            and all(digest(target/k) == v for k, v in mapped["artifacts"].items())
            and portable_digests(target, mapped) == ref["artifacts"], "different 64e mapping")
    sites = identify(json.loads((target/"mapped.json").read_bytes())["modules"][DUT.top])
    (out/"tb.v").write_text(bench(sites))
    (out/"fault.v").write_text(instrument((target/"mapped.v").read_text(), sites[-1]))
    for top, design in (("normal", target/"mapped.v"), ("fault", out/"fault.v")):
        subprocess.run(["iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
                        "-o", top+".vvp", "tb.v", design, model], cwd=out, check=True, timeout=120)
    return dict(mapping=ref["artifacts"], model=MODEL, tools={k: digest(shutil.which(k)) for k in
                ("iverilog", "vvp", "yosys")}, sites=digest(out/"tb.v"), fault_netlist=digest(out/"fault.v"))


def simulate(out, name):
    path = out/(name+".log")
    exe = "normal.vvp" if name == "normal" else "fault.vvp"
    with path.open("wb") as log:
        subprocess.run(["vvp", exe, f"+fault={NAMES.index(name)}"], cwd=out, stdout=log, check=True, timeout=240)
    return path


def rebuild(out, compiler):
    out.mkdir(parents=True, exist_ok=True)
    require(not any(out.iterdir()), "expected empty workspace")
    rows, source = stimulus()
    (out/"stimulus.txt").write_text("".join(word(r["inputs"])+"\n" for r in rows))
    evidence = prepare(out, compiler)
    accepted = list(commands(rows))
    ledger = dict(input_sha256=input_hash(rows), accepted=accepted, runs={})
    summary = {}
    with ThreadPoolExecutor(max_workers=len(NAMES)) as pool:
        logs = pool.map(lambda name: simulate(out, name), NAMES)
        for name, path in zip(NAMES, logs, strict=True):
            with path.open() as log:
                record = trace(name, log, rows, accepted)
            writes = record.pop("writes")
            ledger["runs"][name] = dict(writes=writes, first_output=record["first_output"])
            summary[name] = dict(record, write_count=len(writes), log=digest(path),
                                 writes_sha256=sha256(canonical(writes)).hexdigest())
    (out/"ledger.json").write_bytes(encoded(ledger))
    return dict(evidence, source=source, ledger=digest(out/"ledger.json"), input_sha256=ledger["input_sha256"],
                accepted_sha256=sha256(canonical(accepted)).hexdigest(), runs=summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        out = (args.out or Path(tmp)).resolve()
        result = rebuild(out, args.compiler)
        (out/"results.json").write_bytes(encoded(result))
    if args.compare:
        require(result == json.loads((HERE/"results.json").read_bytes()), "register replay changed")
        print("68 register writes", {k: (r["write_count"], r["first_output"]) for k, r in result["runs"].items()})
    else:
        print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
