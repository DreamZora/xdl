"""Rebuild 66a and evaluate how far HX1K source evidence supports timing checks."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from extensions.ice40.ram import arcs, paths
from xumi_tools.coverage import decode, require
from xumi_tools.project.manifest import digest
from ..stage66route import PERIODS, SEEDS, sdc
from ..stage66route.__main__ import inspect, rebuild
from ..stage66route.audit import fixture
from . import ARCHIVE, HERE, SPEC, assess, local_model, physical
from .sources import sources, verify
from .switches import write_paths


def mutations(module, sdf, result, model, ram, periods):
    errors = {}

    def reject(name, cause, run):
        try:
            run()
        except ValueError as error:
            require(cause in str(error), f"unexpected failure: {error}")
            errors[name] = cause
            return
        raise ValueError(f"missed {name}")

    altered = deepcopy(module)
    altered["settings"]["arch.type"] = "hx8k"
    reject("other_target", "wrong target", lambda: physical(altered, sdf))
    altered = deepcopy(module)
    altered["cells"]["tx_clk$sb_io"]["parameters"]["PIN_TYPE"] = "0"
    reject("registered_input", "unregistered IO", lambda: physical(altered, sdf))
    name = next(n for n, c in module["cells"].items() if c["type"] == "ICESTORM_LC"
                and c["parameters"]["DFF_ENABLE"] == "1" and c["connections"]["SR"])
    altered = deepcopy(module)
    altered["cells"][name]["parameters"]["ASYNC_SR"] = "1"
    reject("asynchronous_sr", "asynchronous control", lambda: physical(altered, sdf))
    wire = next(line for line in sdf.splitlines() if "(INTERCONNECT " in line and "(0:0:0)" not in line)
    forged = re.sub(r"\(\d+:", "(0:", wire)
    reject("fabricated_min", "minimum wire delay", lambda: physical(module, sdf.replace(wire, forged, 1)))
    reject("dropped_wire", "missing wire", lambda: physical(module, sdf.replace(wire, "", 1)))
    bad = deepcopy(result)
    bad["paths"][0]["hold_slack_ps"] = "1"
    reject("hold_pass", "unsupported hold", lambda: assess(bad, ram, model, periods))
    reject("mask_omitted", "wrong zero holds",
           lambda: assess(result, dict(ram, zero_hold=ram["zero_hold"][1:]), model, periods))
    wrong = deepcopy(model)
    wrong["mux_ps"]["InMux"][0][2] = "999"
    reject("mux_change", "switch maximum", lambda: write_paths(module, result, wrong, ram))
    return errors


def run(routes, share):
    reference = decode((HERE.parent/"stage66route/results.json").read_bytes())
    require(digest(share/"nextpnr/ice40/chipdb-1k.bin") == reference["tools"]["chipdb"],
            "different chip database")
    db = share/"fpga-icestorm/chipdb"
    require(digest(db/"chipdb-1k.txt") == reference["tools"]["pin_db"], "different package pins")
    sites = fixture(db/"chipdb-1k.txt")
    library = db/"timings_hx1k.txt"
    model = local_model(library)
    cases = {}
    for name in [f"seed{s}" for s in SEEDS]+["violated"]:
        folder = routes/name
        periods = dict(PERIODS, tx_clk=1) if name == "violated" else PERIODS
        require((folder/"design.sdc").read_text() == sdc(periods), "different clock intent")
        evidence = inspect(folder, sites, periods)
        if name == "violated":
            require(evidence["paths"] == reference["controls"]["violated"], "wrong violated layout")
        else:
            require(evidence == reference["seeds"][name], "changed reference layout")
        module = decode((folder/"routed.json").read_bytes())["modules"]["top"]
        sdf = (folder/"design.sdf").read_text()
        ram = arcs.verify(module, sdf, library)
        ps = {k: v*1000 for k, v in periods.items()}
        result = paths.analyze(module, sdf, ps, ram)
        paths.verify_report(result, decode((folder/"report.json").read_bytes()))
        row = assess(result, ram, model, ps)
        require(row["status"] == ("violated" if name == "violated" else "incomplete"), "wrong verdict")
        cases[name] = dict(row, sdf=evidence["files"]["design.sdf"], pins=physical(module, sdf),
                           writes=write_paths(module, result, model, ram),
                           rejected=mutations(module, sdf, result, model, ram, ps))
    with TemporaryDirectory() as tmp:
        missing = Path(tmp)/"timings_hx1k.txt"
        rejected = []
        for reason in ("missing HX1K library", "wrong HX1K library"):
            try:
                local_model(missing)
            except ValueError as error:
                require(str(error) == reason, error)
                rejected.append(reason)
            else:
                raise ValueError("accepted missing or mismatched model")
            missing.write_bytes(library.read_bytes()+b"\n")
    return dict(cases=cases, spec=SPEC, sources=sources(), tools=reference["tools"], library=model,
                rejected_models=rejected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--routes", type=Path, help="complete stage66route output with the violated case")
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--sources", type=Path, help="optional original PDF and source directory")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    if args.sources:
        verify(args.sources)
    with TemporaryDirectory() as tmp:
        if args.routes is None:
            rebuilt = rebuild(Path(tmp), args.compiler)
            require(rebuilt == decode((HERE.parent/"stage66route/results.json").read_bytes()),
                    "different 66a version, inputs or outputs")
        out = run(args.routes or Path(tmp), Path(os.environ["XUMI_ICE_ROOT"])/"share")
    if args.compare:
        require(out == decode(ARCHIVE.read_bytes()), "changed model inventory")
        print("68c matched 3 incomplete layouts, 1 timing violation and 2 model rejections")
    else:
        print(json.dumps(out, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
