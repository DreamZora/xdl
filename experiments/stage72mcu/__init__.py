"""Compare each rebuilt MCU result against the reviewed checks, without widening tolerances."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.coverage import require
from ..interrupts import generate
from ..mcu.replay import command
from ..stage6a.oracle import _unique_object
from ..stage7d.long_session import encode
from ..stage7d.measure import digest
from ..syntax.verify_rtl import run

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
INPUTS = {
    "r5": ("r5.paired", "experiments/r5/paired.json"),
    "irq": ("interrupts", "docs/measurements/rv32-r6a2.json"),
    "traps": ("r6b.traps", "experiments/r6b/traps/results.json"),
    "dma": ("r6c", "experiments/r6c/results.json"),
    "priority": ("r6c.arbiter.probe", "experiments/r6c/arbiter/priority.json"),
    "shared": ("r6c.shared", "experiments/r6c/shared/results.json"),
    "cache": ("r7.run", "experiments/r7/results.json"),
    "r7hw": ("r7.hardware.system", "experiments/r7/hardware/soc.json"),
}
INPUTS["short"] = INPUTS["cache"]
SHORT = ("handoff/retry", "stale-cpu/quiet", "stale-dma/quiet")
PINS = {
    "r5": "1ac3e0452633d77bf4add81e89554ece380d27544326d6a982a651073a4a2ed9",
    "irq": "89853ddffb1d3c9aa9033c3f363b02556129a589e064bf7ff89d97b1ef09a8eb",
    "traps": "2c5e4a29c7eb4357cbbd45ad74010942a9dc1a2ddcbbe1cd883c95b65bf89e21",
    "dma": "e1a7200f4ca2fdf90a595ea61001c1fd2aaf7956aa794453360801389bc36dc2",
    "priority": "1dcaeb80601bbf9c3fb32b43116e586b488264405705b868df54c48e144f0948",
    "shared": "1ec3455963ed224df46860bac22bc4529a687611f79427ed2bb485e0391b50ce",
    "cache": "6b5989247b7401af59bf2555dfdf1508d84fb412529b39da60e248f35711d096",
    "r7hw": "9e58aa2050d56b614c55ff9458eff5088b20c8f7bf9b9b83bc39956b779593c3",
}


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=_unique_object)


def historical(key):
    path = ROOT/INPUTS[key][1]
    require(digest(path) == PINS["cache" if key == "short" else key], f"changed oracle {path}")
    return read(path)


def width_change(raw, reference):
    """c61ad29f explicitly sizes two concatenated conditional expressions."""
    field = b"16'(interval ? period : count)"
    require(raw.count(field) == 2, "expected exactly two sized reload muxes")
    old = raw.replace(field, field[3:])
    require(len(old) == reference["rtl_bytes"] and sha256(old).hexdigest() == reference["sha256"],
            "other SV changes in interrupt project")
    return dict(sha256=sha256(raw).hexdigest(), rtl_bytes=len(raw))


def irq_sv(out, compiler):
    projects = historical("irq")["projects"]
    fixed = {}
    for name, row in projects.items():
        work = out/("sv-"+name)
        work.mkdir()
        generate.project(work, name)
        raw = run(work, compiler, *command(work, "Mcu"), "--emit", "sv").encode()
        (work/"Mcu.sv").write_bytes(raw)
        fixed[name] = width_change(raw, row["rtl"]["sv"])
    return fixed


def expected(key, compiler, version, fixed):
    """Project only the old ORC branch out. Every remaining field is mandatory."""
    data = historical(key)
    if key == "irq":
        data["binaries"] = {"interpreter": compiler}
        data["tools"][0] = version
        for name, record in data["projects"].items():
            record["engines"] = record["interactive"] = ["interpreter"]
            record["rtl"]["sv"].update(fixed[name])
        for unit in data["units"].values():
            unit["engines"] = ["interpreter"]
            for size in unit.get("additional_sizes", {}).values():
                size["engines"] = ["interpreter"]
    elif key == "traps":
        data["engines"] = ["interpreter"]
        for name, value in (("versions", version), ("fingerprints", compiler)):
            data[name].pop("orc")
            data[name]["interpreter"] = value
    elif key == "r7hw":
        data["tools"].update(version=version, compiler=compiler)
    elif key == "priority":
        data.update(xdl=version, compiler=compiler)
    elif key == "shared":
        data["tools"]["xdl"] = version
        data["orc"] = "unchecked"
    else:
        data["tools"].pop("orc_sha256")
        data["tools"]["xdl_sha256"] = compiler
        if key in ("r5", "dma"):
            data["tools"]["xdl"] = version
        if key == "short":
            data["records"] = {name: data["records"][name] for name in SHORT}
        for row in data["projects" if key in ("r5", "dma") else "records"].values():
            for case in (row.values() if key == "r5" else [row]):
                case.pop("orc_rejection")
    return data


def drop_costs(data):
    for target in data["targets"].values():
        for bag, fields in ((target["cost"], ("yosys_ns", "original_ns", "mapped_ns", "yosys_peak_kib")),
                            (target["cost"]["export"], ("ns", "peak_kib"))):
            for field in fields:
                value = bag.pop(field, None)
                require(type(value) is int and value > 0, f"missing cost {field}")


def equal(path, actual, want):
    if type(actual) is dict and type(want) is dict:
        require(actual.keys() == want.keys(), f"{path}: changed keys {actual.keys() ^ want.keys()}")
        for key in sorted(want):
            equal(path+"."+key, actual[key], want[key])
    elif type(actual) is list and type(want) is list:
        require(len(actual) == len(want), f"{path}: changed count")
        for i, value in enumerate(want):
            equal(f"{path}[{i}]", actual[i], value)
    else:
        require(type(actual) is type(want) and actual == want, f"{path}: expected {want}, got {actual}")


def check(key, raw, compiler, version, fixed=None):
    actual = deepcopy(raw)
    oracle = expected(key, compiler, version, fixed)
    if key == "r7hw":
        drop_costs(actual)
        drop_costs(oracle)
    equal(key, actual, oracle)
    return sha256(encode(actual).encode()).hexdigest()
