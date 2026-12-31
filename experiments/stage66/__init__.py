"""Cross-check the public RAM timing task against independent physical artifacts."""
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest
from ..evidence import read_json
from ..ram_evidence import RAM_1_1_1
from ..stage66route.__main__ import portable

HERE = Path(__file__).resolve().parent
ARCHIVE = HERE/"results.json"


def read(path):
    return json.loads(path.read_bytes())


def validate(out, seed, lock, *, tight=False):
    report = read(out/"coverage.json")
    package = report["extension"]["packages"]["ice40.ram"]
    require(package["version"] == "1.1.1" and package["files"] == lock["packages"]["ice40.ram"]["files"],
            "wrong package")
    require(report["artifacts"] == {p.name: digest(p) for p in out.iterdir() if p.name != "coverage.json"},
            "artifact mismatch")
    spec = report["spec"]
    require(report["seed"] == seed and spec["periods"] == dict(tx_clk=1000 if tight else 10000, rx_clk=20000)
            and spec["ram_clock"] == "rx_clk" and len(report["pins"]) == 65 and len(spec["budgets"]) == 63
            and spec["budgets"]["rx_rst"] == dict(min_ps="150", max_ps="450", reset=True,
                                                   clock="rx_clk", direction="input"), "wrong timing intent")
    require(report["status"] == ("violated" if tight else "incomplete")
            and report["sta"] == "not_signed_off" and report["functional_replay"] == "not_run"
            and report["negative_estimates"] == (33 if tight else 0)
            and report["failed_clocks"] == (["tx_clk$SB_IO_IN_$glb_clk"] if tight else [])
            and set(report["gaps"]) == {"clock_skew", "control_pin_model", "io_pad", "min_delay", "cross_domain"},
            "wrong coverage verdict")
    summary = report["summary"]
    require(summary == read(out/"paths.json")["summary"]
            and report["ram"] == read(out/"arcs.json")["sdf"]
            and report["ram"] == dict(default_setup_ps=100, default_hold_ps=0, setuphold=104, iopath=16),
            "wrong model")
    result = {k: report[k] for k in ("status", "negative_estimates", "failed_clocks", "checked", "summary")}
    if tight:
        require(summary["per_clock"]["tx_clk"]["min_slack_ps"] == "-3414", "wrong violated path")
        return result
    route = read_json(RAM_1_1_1, "experiments/stage66route/results.json")
    files = route["seeds"][f"seed{seed}"]["files"]
    for name, expected in files.items():
        file, _, tag = name.partition("@")
        require((portable(out/file) if tag else digest(out/file)) == expected, f"wrong layout {name}")
    require(portable(out/"mapped.json") == route["mapping"]["mapped.json@YOSYS"], "different RAM map")
    reference = read_json(RAM_1_1_1, "experiments/stage66paths/results.json")[str(seed)]
    sha = sha256(json.dumps(read(out/"paths.json"), sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    require(sha == reference["paths_sha256"] and report["checked"] == reference["matched"], "path mismatch")
    return result | dict(paths_sha256=sha, bitstream=files["design.asc"], sdf=files["design.sdf"])
