"""Extract only measured numbers and checked identifiers from private TD reports."""
import re
from xml.etree import ElementTree


class Rejected(Exception):
    """The run is not a usable sample."""


def require(value, reason):
    if not value:
        raise Rejected(reason)
    return value


def field(text, pattern, label):
    match = require(re.search(pattern, text, re.MULTILINE), "missing " + label)
    return match[1]


def report(work, name):
    path = work / name
    require(path.is_file() and path.stat().st_size, "missing " + name)
    return path.read_text(errors="replace")


def phases(work, sample):
    path = work / "phases.tsv"
    times = sample["phase_us"] = {}
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        name, value = line.split("\t")
        if value == "start":
            sample["unfinished"] = name
        else:
            require(sample.pop("unfinished") == name and name not in times, "invalid timeline")
            times[name] = int(value)
            require(times[name] >= 0, "clock moved backwards")


def stage(work, name, top):
    area = report(work, name + ".area")
    require(f"Model: {top} Device: EG4S20NG88" in area, "area report identity")
    qor = report(work, name + "_report.qor")
    require(f"Report {name} stage QoR done." in qor, "incomplete " + name + " QoR")
    counts = {k: int(v) for k, v in re.findall(r"^#(\w+)\s+(\d+)", area, re.M)}
    require({"lut", "reg", "pad", "gclk", "bram", "bram32k", "dsp"} <= counts.keys(),
            "incomplete " + name + " utilization")
    metrics = {key.strip(): int(n) for key, n in re.findall(r"^\|([^|]+)\|\s*(-?\d+)\s*\|", qor, re.M)}
    require({"#slices", "Setup WNS", "Setup TNS"} <= metrics.keys(), "incomplete " + name + " QoR")
    return dict(utilization=counts, qor=metrics)


def inspect(work, sample, pins, log):
    case = sample["case"]
    phases_us = sample["phase_us"]
    expected = ["strategies", "import_device", "settings", "read_hdl", "constraints",
                "optimize_rtl", "optimize_gate", "legalize_phy_inst", "gate_reports",
                "place", "place_reports", "route", "route_reports", "final_sta", "bitgen"]
    require(list(phases_us) == expected and "unfinished" not in sample, "incomplete timeline")
    sample["other_ns"] = sample["steps"][-1]["wall_ns"] - 1000 * sum(phases_us.values())
    require(sample["other_ns"] >= 0, "inconsistent clocks")
    sample["build"] = field(log, r"Build number\s*=\s*([\d.]+)", "build number")
    require(sample["build"] == "6.2.3.218141", "uncalibrated TD version")
    require(f'import_device eagle_s20.db -package EG4S20NG88 -speed {case["grade"]}"' in log,
            "device import")
    require(f'set_param place seed {case["seed"]}"' in log, "placement seed command")
    require("Placer runs in 1 thread(s)" in log and "Route runs in 1 thread(s)" in log, "thread cap")
    for stem, default in (("syn", "Default_Synthesis_Strategy"), ("phy", "Default_PhysicalDesign_Strategy")):
        settings = (work / (stem + ".txt")).read_text().splitlines()
        require(bool(settings) == (case[stem] != default), "unexpected preset export")
        require(all(f'start command "{line}"' in log for line in settings), "missing preset assignments")
    require(not re.search(r"\b(?:ERROR:|SYN-5011|SYN-6021|USR-8226)", log), "TD diagnostic")

    image = work / "design.bit"
    require(image.is_file() and image.stat().st_size > 0, "missing bitstream")
    sample["image_bytes"] = image.stat().st_size
    sample["resources"] = {name: stage(work, name, case["top"]) for name in ("gate", "place", "route")}
    # A nonzero QoR count alone misses the first RX stage absorbed by a PAD.
    release = "released_reg" if case["design"] == "hand_blink" else "xumi$sys$release_reg"
    wanted = {f"{release}[0]", f"{release}[1]"}
    if case["top"] == "yadan_monitor":
        wanted.update(("sampled_reg", "xumi$sampled$meta_reg"))
    cells = field(log, r"^get_cells num\[\d+\] : (.+)$", "synchronizer cells").split()
    require(set(cells) == wanted and len(cells) == sample["resources"]["gate"]["qor"]["#async_reg"],
            "missing or extra synchronizer")
    sample["gate_sync_cells"] = cells
    route_log = log.partition('start command "route"')[2]
    slices = require(re.search(r"(\d+) mslices, (\d+) lslices", route_log), "route input mix")
    sample["route_input"] = dict(mslices=int(slices[1]), lslices=int(slices[2]))
    area = report(work, "route.area")
    io = re.findall(r"^\s*(\w+)\s+(INPUT|OUTPUT|INOUT)\s+(P\d+)\s+(\w+)\s+PAD\s+(\S+)\s+(\w+)\s+(\w+)", area, re.M)
    require(len(io) == len(pins) == sample["resources"]["route"]["utilization"]["pad"], "IO count")
    require({p: (direction, pin, standard) for p, direction, pin, standard, _, _, _ in io} == pins, "pin binding")
    sample["io"] = [dict(name=p, direction=d, pin=n, standard=s, drive=drive, pull=pull, pack=pack)
                    for p, d, n, s, drive, pull, pack in io]
    require(all(p["pack"] == "NONE" for p in sample["io"] if p["name"] == "rx"), "RX register packed")

    for name in ("exceptions", "ignored"):
        report(work, name + ".rpt")
    try:
        clocks = ElementTree.fromstring(report(work, "clocks.rpt")).findall(".//clock_group")
    except ElementTree.ParseError:
        raise Rejected("invalid clock report") from None
    require(len(clocks) == 1 and clocks[0].get("name") == "clk" and clocks[0].get("size") == "1",
            "clock source count")
    timing = report(work, "final.rpt")
    for key, want in (("Top Model", case["top"]), ("Device", "EG4S20NG88"),
                      ("Speed", case["grade"]), ("Confidence", "Routed")):
        require(field(timing, rf"^{key}\s*:\s*(\S+)", key) == want, "unexpected " + key)
    for corner in ("Slow", "Fast"):
        require(re.search(rf"^{corner}\s*\|\s*yes\s+yes", timing, re.M), "incomplete timing corners")
    period = float(field(timing, r"\bperiod=([\d.]+)", "actual period"))
    require(period == 41.666 and re.search(r"clk0:\s+24\.000\s+\d+\s+clk\s*$", timing, re.M),
            "unexpected TD clock or precision")
    counts = re.findall(r"^\d+\. checking (.+?)\((\d+)\) \((HIGH|MEDIUM)\)", report(work, "checks.rpt"), re.M)
    require(len(counts) == 14, "incomplete constraint checks")
    checks = {key: int(n) for key, n, _ in counts if int(n)}
    coverage = float(field(timing, r"STA coverage\s*:\s*([\d.]+)%", "coverage"))
    slacks = {k: float(field(timing, k + r":\s*(-?[\d.]+)ns", k)) for k in ("SWNS", "STNS", "HWNS", "HTNS")}
    route_qor = sample["resources"]["route"]["qor"]
    for key, name in zip(slacks, ("Setup WNS", "Setup TNS", "Hold WNS", "Hold TNS")):
        require(round(slacks[key] * 1000) == route_qor.get(name), "QoR and STA disagree")
    sample["sta"] = dict(period_ns=period, coverage_pct=coverage, slack_ns=slacks, checks=checks,
                         internal_slack_ok=min(slacks.values()) >= 0 and slacks["STNS"] == slacks["HTNS"] == 0)
    require(not any(int(n) and level == "HIGH" for _, n, level in counts), "high-severity timing check")
