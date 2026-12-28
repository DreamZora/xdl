"""Compare named observations with independent P2 and stage 24 records."""
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PKG = ROOT/"extensions/ihp/sg13g2"
PROJECT = ROOT/"examples/stage10"
BASE = "2ffba66c79aaba805f606306f6435d239a91b8eab216f6bc2f3332841f2a54e7"
NAME = "ihp.sg13g2"
FAST, TYP, SLOW = CORNERS = ("fast_1p32V_m40C", "typ_1p20V_25C", "slow_1p08V_125C")
ADD = {"control": ("p10", "ports"), "speed": ("p1", "ports"), "peripheral": ("p10", "peripheral")}
BRIDGE = {"divide": ("generated", "generated"), "tight": ("tight", "generated"),
          "level": ("level", "unknown"), "level-async": ("level", "level-async")}
STATUS = {"control": "met", "speed": "violated", "peripheral": "violated",
          "divide": "checked", "tight": "violated", "level": "unresolved", "level-async": "checked"}
P2 = HERE.parent/"constraints/modes/evidence/rtlil/views.tsv"
LEVEL = HERE.parent/"stage24/paths.tsv"


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def corners(name):
    return (TYP,) if name.startswith("level") else CORNERS


def rows(path):
    with path.open() as src:
        yield from csv.DictReader(src, delimiter="\t")


def named(report, pin):
    if "/" not in pin:
        return pin
    entry, = report["resources"]["aliases"][pin.split("/")[0]]
    return entry["signal"].removeprefix("PipeAdd.")


def reference(name, corner):
    if name in ADD:
        return sorted([[r["launch"], r["capture"], r["check"], int(r["arrival_fs"]),
                        int(r["required_fs"]), int(r["slack_fs"])]
                       for r in rows(P2) if r["mode"] == name and r["corner"] == corner])
    return [[r[k] for k in ("chain", "stage", "mode", "start", "end", "status", "launch_ns",
                            "capture_ns", "slack_ns")]
            for r in rows(LEVEL) if r["case"] == name and r["corner"] == corner]


def verify(name, report):
    require(report["status"] == STATUS[name] and report["vivado"] == "not_run", name)
    require(set(report["views"]) == set(corners(name)) and report["map_corner"] == TYP, name)
    if name in ADD:
        period = "1" if name == "speed" else "10"
        require(report["clock"] == "clk" and report["waveform_ns"] == [period, "0", str(int(period)/2).removesuffix(".0")]
                and report["resources"]["registers"] == 13, name)
    else:
        chain, = report["chains"]
        require(chain["edges"] == ["rising", "falling", "falling"] and report["full_design"] == "not_run"
                and report["unresolved"] == ([chain["first"]] if name == "level" else []), name)
    views = {}
    for corner, view in report["views"].items():
        if name in ADD:
            expected, waived = 82, 0
            points = sorted([[named(report, r["start"]), named(report, r["end"]), r["mode"],
                              r["arrival_fs"], r["required_fs"], int(Decimal(r["slack_ns"])*10**6)]
                             for r in view["checks"]])
            times = [Decimal(p["slack_ns"]) for p in view["checks"]]
        else:
            expected, waived = 4, (2 if name == "level-async" else 0)
            points = [[str(p.get(k, "-")) for k in ("chain", "stage", "mode", "start", "end", "status",
                                                     "launch_ns", "capture_ns", "slack_ns")]
                      for p in view["points"]]
            times = [Decimal(p["slack_ns"]) for p in view["points"] if p["status"] != "waived"]
            if BRIDGE[name][1] == "generated":
                tick = 100000 if name == "tight" else 10000000
                require([p["interval_fs"] for p in view["points"]] == [0, tick, 0, tick*2], name)
        require(len(points) == view["expected"] == expected and len(times) == view["observed"] == expected-waived
                and view.get("waived", 0) == waived, (name, corner, "coverage"))
        prior = reference(name, corner)
        if name == "divide" and corner != TYP:
            # The old table did not include fast and slow for this waveform.
            require(not prior and [p[:6] for p in points] == [p[:6] for p in reference(name, TYP)],
                    (name, corner, "endpoints"))
        else:
            require(points == prior, (name, corner, "archived observations differ"))
        views[corner] = dict(expected=expected, observed=len(times), waived=waived, previous=len(prior),
                             violations=sum(t < 0 for t in times), worst_ns=str(min(times)),
                             points_sha256=fingerprint(points))
    return views
