"""Perturb copies of real reports while keeping the original receipt intact."""
from pathlib import Path
import json

from xumi_tools.coverage import assess, contract, decode, require
from xumi_tools.coverage.paths import endpoints
from ..stage7d.measure import digest


HERE = Path(__file__).resolve().parent
EXPECTED = {
    "soft": ("elaborated", "violated", 48, 48),
    "dsp": ("elaborated", "uncovered", 0, 16),
    "ram": ("elaborated", "met", 16, 16),
    "blackbox": ("blackbox", "met", 16, 16),
}


def faults(base, root):
    ram = base/"ram"
    source = ram/"report.json"
    args = dict(contract_path=HERE/"ram.toml", netlist=ram/"mapped.json",
                routed=ram/"routed.json", report=source, model_root=root)
    try:
        assess(**dict(args, report=base/"soft"/"report.json"), receipt=ram/"receipt.json")
    except ValueError as e:
        require("receipt does not match" in str(e), "wrong binding diagnostic")
    else:
        raise ValueError("swapped report accepted")
    out = dict(swapped="receipt_mismatch")
    bad = base/"faults"
    bad.mkdir()
    wrong = dict(args, model_root=bad, receipt=ram/"receipt.json", elaborate=True)
    out["missing"] = assess(**wrong)["model"]["status"]
    (bad/"cells_sim.v").write_text("module Empty; endmodule")
    out["modified"] = assess(**wrong)["model"]["status"]
    out["unbound"] = assess(**args, elaborate=True)["selected_checks_passed"]
    out["not_executed"] = assess(**args, receipt=ram/"receipt.json")["model"]["status"]

    spec = contract(args["contract_path"].read_bytes())["timing"]
    sinks = endpoints(spec, decode(args["netlist"].read_bytes())["modules"]["Ram"],
                      decode(args["routed"].read_bytes())["modules"]["top"])
    report = decode(source.read_bytes())
    pins, missing = next((r["endpoints"], pin) for r in report["detailed_net_timings"]
                         for pin in r["endpoints"] if pin["port"] in sinks.get(pin["cell"], {}))
    pins.remove(missing)
    changed = bad/"drop.json"
    changed.write_text(json.dumps(report))
    partial = assess(**dict(args, report=changed))["timing"]
    require(partial["missing"] == [dict(cell=missing["cell"], port=missing["port"])],
            "did not localize missing pin")
    out["drop"] = dict(status=partial["status"], measured=partial["measured_pins"])
    report = decode(source.read_bytes())
    report["fmax"][spec["clock"]]["constraint"] = 12
    changed = bad/"frequency.json"
    changed.write_text(json.dumps(report))
    out["frequency"] = assess(**dict(args, report=changed))["timing"]["status"]
    return out


def verify(results):
    require(results["faults"] == dict(swapped="receipt_mismatch", missing="missing_model",
            modified="model_mismatch", unbound=False, not_executed="files_checked",
            drop=dict(status="incomplete", measured=15), frequency="wrong_frequency"), "fault escaped")
    require(results["cases"].keys() == EXPECTED.keys(), "case set changed")
    for name, expected in EXPECTED.items():
        path = HERE/(name+".toml")
        plan = contract(path.read_bytes())
        row = results["cases"][name]
        item, replay = row["coverage"], row["mapped_replay"]
        m, t = item["model"], item["timing"]
        require(item["inputs"]["contract"] == digest(path) and item["binding"] == "checked"
                and item["cells"] == plan["cells"] and m["files"] == plan["model"]["files"]
                and item["functional_replay"] == "not_run", name+" binding")
        require((m["status"], t["status"], t["measured_pins"], t["required_pins"]) == expected
                and t["registers"] == 16 and len(t["missing"]) == expected[3]-expected[2]
                and t["frequency_hz"] == plan["timing"]["frequency_hz"]
                and item["selected_checks_passed"] == (name == "ram"), name+" coverage")
        if name == "dsp":
            require(not {"critical_ps","slack_ps","achieved_mhz"}.intersection(t), "false timing")
        else:
            require(t["critical_ps"] + t["slack_ps"] == 1e12/t["frequency_hz"]
                    and abs(t["critical_ps"]-1e6/t["achieved_mhz"]) < 1
                    and (t["slack_ps"] < 0) == (name == "soft"), name+" timing")
        if name in ("soft", "dsp"):
            require(replay["pairs"] == 65536, "partial replay")
        elif name == "ram":
            require(replay["cycles"] == 1540 and replay["observations"] == 3079, "partial RAM trace")
        else:
            require(replay == dict(status="not_run") and m["blackboxes"] == ["DP16KD"], "black box")
