"""Challenge the adapter with altered copies of a real routed design."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from xumi_tools.iceproduct import prepare, require
from xumi_tools.iceproduct.__main__ import load, run
from xumi_tools.iceproduct.timing import check

HERE = Path(__file__).resolve().parent


def mutations(work):
    target = (HERE/"product.toml").read_bytes()
    cfg = load(target)
    vendor = Path(os.getenv("XUMI_ICE_ROOT", "/usr"))/"share/fpga-icestorm/chipdb/timings_up5k.txt"
    lib = vendor.read_bytes()
    netlist = (work/"smul/net.json").read_bytes()
    root = work/"smul/cluster-41"
    src = json.loads(netlist)
    route = json.loads((root/"routed.json").read_bytes())["modules"]["top"]
    text = (root/"timing.sdf").read_text()
    mode = (True, 16)
    def audit(m=route, sdf=text, db=lib):
        return check(m, sdf, db, cfg, "cluster", mode)
    result, paths = audit()
    require(len(paths) == 280 and result == {k:json.loads((root/"setup.json").read_bytes())[k]
                                             for k in result}, "different original")
    out = {}

    def reject(key, fn, reason):
        try:
            fn()
        except ValueError as e:
            require(reason in str(e), f"{key}: unexpected error {e}")
            out[key] = str(e)
        else:
            raise ValueError(f"accepted {key}")

    wrong = deepcopy(src)
    cells = wrong["modules"][cfg["top"]]["cells"]
    mac, = [c for c in cells.values() if c["type"] == "SB_MAC16"]
    mac["connections"]["A"][15] = "0"
    reject("zero_extended", lambda: prepare(wrong, cfg, "dual"), "operand A")
    reject("db", lambda: audit(db=lib+b"\n"), "database")
    reject("scale", lambda: audit(sdf=text.replace("1ps", "1ns")), "timescale")
    for param, value in (("A_SIGNED","0"),("A_REG","1"),("NEG_TRIGGER","1"),("BOTOUTPUT_SELECT","01")):
        bad = deepcopy(route)
        bad["cells"][result["cell"]]["parameters"][param] = value
        reject(param, lambda: audit(bad), "bypass")
    worst = result["critical"]
    bad = deepcopy(route)
    dst = bad["cells"][worst["capture"]]
    dst["connections"]["CLK"] = dst["connections"]["SR"]
    reject("clock", lambda: audit(bad), "routed register")
    bad = deepcopy(route)
    dsp = bad["cells"][result["cell"]]["connections"]
    dsp["O_1"], dsp["O_0"] = dsp["O_0"], dsp["O_1"]
    reject("swap", lambda: audit(bad), "capture mismatch")
    bad = deepcopy(route)
    bad["cells"][worst["launch"]]["attributes"]["NEXTPNR_BEL"] = "X1/Y1/lc0"
    reject("wrong_site", lambda: audit(bad), "misplaced")
    line, = [s for s in text.splitlines() if "(INTERCONNECT" in s and
             s.split()[2] == result["cell"]+"/A_15"]
    reject("missing_sign_route", lambda: audit(sdf=text.replace(line, "")), "missing SDF interconnect")
    reject("duplicate", lambda: audit(sdf=text.replace(line, line+"\n"+line)), "duplicate SDF net")
    line, = [s for s in text.splitlines() if "(INTERCONNECT" in s and
             s.split()[2] == worst["capture"]+"/CLK"]
    changed = re.sub(r"\(\d+:\d+:\d+\)", "(1:1:1)", line)
    reject("clock_skew", lambda: audit(sdf=text.replace(line, changed)), "nonuniform")
    drop_setup = re.sub(r".*SETUPHOLD \(negedge I0\).*", "", text)
    reject("setup", lambda: audit(sdf=drop_setup), "missing setup")
    line, = [s for s in text.splitlines() if "(INTERCONNECT" in s and
             s.split()[2] == worst["capture"]+"/I0"]
    changed = line.replace(str(worst["from_dsp"]), str(worst["from_dsp"]+4000))
    slower, _ = audit(sdf=text.replace(line, changed))
    require(slower["status"] == "violated" and slower["slack_ps"] == -127, "missed delay")
    out["slower_ps"] = slower["slack_ps"]
    with TemporaryDirectory() as tmp:
        fresh = run(Path(tmp)/"run", netlist, target, "cluster", 41)
        require(fresh == json.loads((root/"setup.json").read_bytes()), "rebuild failed")
    return out


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--build", type=Path, required=True)
    print(json.dumps(mutations(cli.parse_args().build), indent=2, sort_keys=True))
