"""Validate all placements against the actual routed pins, paths and original netlist."""
from functools import cache
import gzip
from hashlib import sha256
import json

from . import HERE, MODES, SEEDS, SOURCE, TEMPERATURE, script
from ..rtl_map.audit import require
from ..stage7d.measure import digest
from ..stage52pipe.check import timing
from ..stage53logic import BASE, COUNT, stimulus
from ..stage53logic.replay import BENCH

FLOWS = ("baseline", "abc", "builtin", "mapped")


def files():
    return {p.name: digest(p) for p in (SOURCE, BENCH, HERE/"map.v", HERE/"place.py")}


@cache
def vectors(op):
    return sha256(stimulus(MODES[op]).encode()).hexdigest()


def verify(data, reports):
    old = json.loads(BASE.read_bytes())
    require(data["device"] == old["device"] == "UP5K-SG48" and data["target_mhz"] == 50 and
            data["temperatures"] == TEMPERATURE and data["latency"] == 1, "changed experiment")
    require(data["files"] == files(), "stale source, bench, mapping or placement hook")
    for k in ("chipdb", "yosys", "yosys-abc", "nextpnr-ice40", "iverilog", "vvp", "model"):
        require(data["tools"][k] == old["tools"][k], "changed "+k)
    mapped = data["mappings"]
    require(set(mapped) == {f"{op}/{s}" for op in MODES for s in FLOWS}, "missing mapping")
    for key, row in mapped.items():
        op, stage = key.split("/")
        ref = old["cases"][op+"/rtlil/soft"]
        require(row["rtlil"] == ref["hashes"]["dut.il"] and row["script"] == script(op, stage),
                "changed stage 51 product or synthesis script")
        cells = row["cells"]
        require(cells["SB_DFFSR"] == 32 and set(cells) == {"SB_DFFSR", "SB_LUT4", "SB_CARRY"},
                "state changed or hard block used")
        require(row["samples"] == COUNT and row["vectors"] == vectors(op) and
                row["interpreter_samples"] == (COUNT if stage == "mapped" else 0), "incomplete replay")
    rows = data["routes"]
    expected = {k+"/41" for k in mapped}
    expected |= {f"{op}/{s}/{seed}" for op in MODES for s in ("free", "fixed") for seed in SEEDS}
    require(set(rows) == set(reports) == expected, "incomplete placement matrix")
    require({r["packed_v"] for r in rows.values()} == set(data["packed"]), "missing packed circuit")
    for key, row in rows.items():
        op, stage, seed = key.split("/")
        replay = data["packed"][row["packed_v"]]
        require(replay["op"] == op and replay["verilog_2005"] == COUNT and replay["vectors"] == vectors(op)
                and replay["systemverilog_2012_first_error"] == "after edge 1 expected=0000 result=xxxx",
                "incorrect packed replay or cold-start classification")
        report = reports[key]
        used = {k: v["used"] for k, v in report["utilization"].items() if v["used"]}
        require(used == row["used"] and used["SB_IO"] == 34 and
                set(used) == {"ICESTORM_LC", "SB_GB", "SB_IO"}, "unexpected packed cells")
        sites = report["logic_sites"]
        require(len(sites) == len(set(sites.values())) == used["ICESTORM_LC"] and
                report["routed_register_inputs"].keys() <= sites.keys(), "invalid placement")
        stats = timing(report, 32, {})
        require(stats == row["timing"], "incorrect timing summary")
        strict = stage == "fixed" or (stage == "free" and seed == "41")
        require(row["strict"] == strict and (not strict or stats["status"] == "pass"), "timing violation")
        if stage == "baseline":
            prior = old["cases"][op+"/rtlil/soft"]
            require(stats["delay_ps"] == prior["timing"]["delay_ps"] and used == prior["used"],
                    "baseline not reproduced")
        if stage in ("free", "fixed"):
            require(row["packed_v"] == rows[op+"/mapped/41"]["packed_v"], "changed packed logic")
        if stage == "fixed":
            require(sites == reports[op+"/free/41"]["logic_sites"], "different internal sites")
    for op in MODES:
        for group in ("free", "fixed"):
            outputs = {rows[f"{op}/{group}/{seed}"]["asc"] for seed in SEEDS}
            require(len(outputs) == len(SEEDS), "duplicate ASC across seeds")


def load(folder=HERE):
    data = json.loads((folder/"results.json").read_bytes())
    reports = json.loads(gzip.decompress((folder/"reports.json.gz").read_bytes()))
    verify(data, reports)
    return data, reports
