"""Validate a complete measurement set against the older, independent flows."""
from copy import deepcopy
from hashlib import sha256
import json
import re
import tomllib

from ..stage39b.shared import design, word
from . import CASES, HERE, expected, require


def file_data(relative):
    return json.loads((HERE.parent / relative).read_bytes())


def is_hash(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def validate_tools(tools, hx, ecp):
    hashes = tools["compilers"]
    require(set(hashes) == {"default", "forward_sv", "forward_il"} and
            len(set(hashes.values())) == 3 and all(map(is_hash, hashes.values())), "invalid compilers")
    device = tomllib.loads((HERE.parents[1]/"examples/stage11/device.toml").read_text())["config"]
    ice = dict(versions=hx["versions"], sha256=hx["sha256"].copy(),
               chipdb=device["chipdb_sha256"], command=[
                   "nextpnr-ice40", "--hx1k", "--package", "tq144", "--seed", "41",
                   "--placer", "heap", "--router", "router1", "--freq", "25"])
    ice["model"] = ice["sha256"].pop("cells_sim")
    require(tools["hx1k"] == ice and tools["ecp5"] == {k: v for k, v in ecp.items() if k != "compilers"},
            "changed target tools, device, model or constraint")


def validate_row(name, row, baseline, golden, original):
    hx = name == "hx1k"
    if hx:
        ff = sum(count for k, count in baseline["mapped"].items() if k.startswith("SB_DFF"))
        block = baseline["mapped"].get("SB_RAM40_4K", 0)
        ram = {"SB_RAM40_4K": block} if block else {}
        failed = baseline["placement"] == "failed"
        logic = row["logic"]
        require(row["pins_sha256"] == baseline["sha256"]["pins.pcf"], "wrong pinout")
        require(set(logic) == {"SB_LUT4", "ICESTORM_LC"} and 0 < logic["SB_LUT4"] <= logic["ICESTORM_LC"]
                and (logic["ICESTORM_LC"] > 1280) == failed, "wrong capacity")
        if original or not failed:
            require(logic["ICESTORM_LC"] == baseline["LC"] and
                    logic["SB_LUT4"] == baseline["mapped"]["SB_LUT4"], "HX1K resource mismatch")
        if failed:
            require(row["placement"] == row["status"] == "over_capacity" and not row["sink_ps"]
                    and "period_ps" not in row and "bitstream_sha256" not in row and
                    "no BELs remaining" in row["error"], "missing expected placement failure")
        else:
            require(is_hash(row["bitstream_sha256"]), "missing bitstream")
            if original:
                require(row["bitstream_sha256"] == baseline["chip"]["sha256"], "wrong bitstream")
                require(row["sink_ps"] == baseline["paths"]["launch_sink_ps"] and
                        row["period_ps"] == baseline["paths"]["period_ps"], "HX1K path mismatch")
    else:
        failed = False
        ff = baseline["mapped"]["TRELLIS_FF"]
        ram = {k: baseline["mapped"][k] for k in ("TRELLIS_DPR16X4", "DP16KD") if k in baseline["mapped"]}
        require(row["logic"] == dict(TRELLIS_COMB=baseline["packed"]["TRELLIS_COMB"]),
                "ECP5 resource mismatch")
        require((not original or row["sink_ps"] == baseline["sink_ps"]) and
                row["period_ps"] == max(row["sink_ps"]),
                "ECP5 path mismatch")
    require(row["ram"] == ram and row["ff"] == ff, "wrong memory or register count")
    if not failed:
        require(row["placement"] == "routed" and len(row["sink_ps"]) == 16 and
                all(0 < t <= row["period_ps"] <= 40000 for t in row["sink_ps"]), "incomplete timing")
    if "DP16KD" in ram:
        require(row["model"] == "blackbox" and row["status"] == "missing_model" and
                "trace_sha256" not in row, "unchecked model")
    else:
        require(row["model"] == "digital" and row["trace_sha256"] == golden and
                (failed or row["status"] == "passed"), "wrong replay status")


def validate(report):
    """Reject missing, mixed and misattributed evidence. Does not replace a hardware rebuild."""
    hx = file_data("stage39b/results.json")
    ecp = file_data("stage39ecp/result.json")
    costs = file_data("stage39cost/report.json")["cases"]
    validate_tools(report["tools"], hx["tools"], ecp["tools"])
    cases = report["cases"]
    require([(r["depth"], r["variant"], r["image"]) for r in cases] == CASES, "wrong case set")
    old = {(r["depth"], r["variant"]): r for r in ecp["cases"]}
    traces = {(d, i): sha256(expected(d, i)[1].encode()).hexdigest() for d in (8, 256)
              for i in ("original", "edited")}
    for (d, variant, image), row in zip(CASES, cases, strict=True):
        prior = hx["cases"][f"{d}_{variant}"]
        e = old[d, variant]
        original = image == "original"
        trace = traces[d, image]
        if original:
            require(trace == prior["trace"]["sha256"], "changed original observations")
        data = "".join(f"{word(i) if i or original else 0:04x}\n" for i in range(d))
        compiler = variant if variant.startswith("forward") else "default"
        cost = costs[f"{d}/{variant}"]
        output = cost["sha256" if original else "edit_sha256"]
        require(row["output_sha256"] == output and (not original or output == e["output_sha256"]),
                "wrong output identity")
        require(row["source_sha256"] == sha256(design(d, variant == "manual_sv").encode()).hexdigest()
                and row["image_sha256"] == sha256(data.encode()).hexdigest()
                and row["stimulus_sha256"] == prior["sha256"]["stimulus.txt"]
                and row["compiler_sha256"] == report["tools"]["compilers"][compiler]
                and row["cycles"] == 6*d+4 and row["trace_sha256"] == trace, "wrong input identity")
        references = dict(hx1k=prior, ecp5=e["native"])
        if "distributed" in e:
            references["ecp5_nobram"] = e["distributed"]
        require(row["targets"].keys() == references.keys(), "missing or extra configuration")
        for name, baseline in references.items():
            validate_row(name, row["targets"][name], baseline, trace, original)
    negative = report["negative"]
    for name, diagnostic in (("hx1k", "missing setup"), ("ecp5", "missing downstream timing path")):
        clock = negative[name]["clock"]
        require(clock["status"] == "unconstrained" and clock["implicit_mhz"] == 12
                and 0 < clock["period_ps"] < 40000, "unrequested clock accepted")
        require(negative[name]["endpoint"] == dict(bit=0, status="incomplete", diagnostic=diagnostic),
                "missed endpoint loss")
    require("expected 2 S 0000000000000000 0000000000000000, got 2 S 0101101010010001"
            in negative["stale_bitstream"], "stale image undetected")


def compare_rebuild(report, archived):
    """Check all results, substituting only the freshly observed compiler identities."""
    validate(report)
    validate(archived)
    pinned = deepcopy(archived)
    actual = report["tools"]["compilers"]
    changed = [k for k, value in pinned["tools"]["compilers"].items() if actual[k] != value]
    pinned["tools"]["compilers"] = actual
    for row in pinned["cases"]:
        key = row["variant"] if row["variant"].startswith("forward") else "default"
        row["compiler_sha256"] = actual[key]
    require(report == pinned, "hardware evidence changed")
    return changed
