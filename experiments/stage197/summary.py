"""Recheck a complete host screening window. No execution of commands in the log."""
import argparse
from collections import defaultdict
from copy import deepcopy
import json
import math
from pathlib import Path
import re
from statistics import median

from experiments.evidence_output import new_report, save_report
from .reference import CASES, PACKAGES, PRODUCTION, SEEDS, SOURCES, VIEWS, commands, require, schedule


def check_environment(env):
    require(env["execution"] == "external_only" and env["part"] == "CCGM1A1-FBGA324"
            and env["signoff"] is False and env["independent_routing"] is False, "scope")
    require(env["revision"] == env["checkout_revision"]
            and re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", env["revision"]), "revision")
    require(env["xumi_profile"] == "release" and env["cmake_recipe"] == "MinSizeRel", "build")
    require(env["sources"] == SOURCES and env["packages"] == PACKAGES
            and SOURCES[1].split("/")[-1] in env["nextpnr_version"]
            and env["xumi_version"].startswith("xumi ") and "0.52" in env["yosys_version"], "versions")


def check_quality(design, quality):
    case = CASES[design]
    require(quality["samples"] == dict.fromkeys(VIEWS, case["samples"]), "replay")
    require(quality["roundtrip"] is True and quality["image_bytes"] > 0
            and quality["decoded_fields"] > 0 and quality["package"] == "FBGA324"
            and quality["readback"] == "configuration", "configuration")
    require(quality["pins"] == case["pins"] and quality["setup_endpoints"] == case["setup_endpoints"],
            "coverage")
    mapped, placed = quality["mapped"], quality["placed"]
    require(all(type(n) is int and n > 0 for n in [*mapped.values(), *placed.values()])
            and mapped.get("CC_BRAM_20K", 0) == placed.get("RAM", 0) == case["brams"]
            and quality["ram_init_bits"] == 20480 * case["brams"]
            and mapped["CC_DFF"] == placed["CPE_FF"] == case["flops"]
            and placed["IOSEL"] == case["pins"] and placed["CPE_L2T4"] > 0, "resources")
    freq = quality["fmax_mhz"]
    delay = quality["critical_ns"]
    require(quality["corner"] == "WORST" and quality["mode"] == "SPEED"
            and quality["clock"] == "$iopadmap$clk" and quality["target_mhz"] == 10
            and math.isfinite(freq) and freq >= 10 and 0 < delay <= 100
            and abs(1000 / freq - delay) < .01, "setup estimate")
    require(re.fullmatch("[01]+", quality["tool_seed"]), "tool seed")


def validate(env, rows):
    check_environment(env)
    expected = list(schedule(env["cpus"]))
    require(len(rows) == len(expected), "sample count")
    seeds = {}
    for spec, row in zip(expected, rows, strict=True):
        require(row["case"] == spec, "sample order")
        require(row["status"] == "ok", "failed sample")
        recipe = commands(env["paths"], spec["design"], spec["seed"])
        require([s["name"] for s in row["steps"]] == list(recipe), "stage list")
        end = 0
        for step in row["steps"]:
            require(step["argv"] == recipe[step["name"]], "tool arguments")
            require(step["exit_code"] == 0 and step["timeout"] is False, "failed step")
            require(all(type(step[k]) is int and step[k] > 0 for k in ("wall_ns", "cpu_ns", "peak_kib"))
                    and type(step["start_ns"]) is int and step["start_ns"] >= end, "timeline")
            end = step["start_ns"] + step["wall_ns"]
        require(type(row["elapsed_ns"]) is int and row["elapsed_ns"] >= end, "elapsed")
        check_quality(spec["design"], row["quality"])
        seed, actual = spec["seed"], row["quality"]["tool_seed"]
        require(seeds.setdefault(seed, actual) == actual, "seed drift")
    require(len(set(seeds.values())) == len(SEEDS), "repeated seed")


def distribution(values):
    values = sorted(values)
    return dict(p50=median(values), p95=values[math.ceil(.95 * len(values)) - 1], maximum=max(values))


def summarize(env, rows):
    validate(env, rows)
    groups = defaultdict(list)
    for row in rows:
        case = row["case"]
        groups[(case["window"], case["design"])].append(row)
    result = []
    for (window, design), group in groups.items():
        metrics = defaultdict(lambda: defaultdict(list))
        for row in group:
            steps = {step["name"]: step for step in row["steps"]}
            for name in PRODUCTION:
                for key in ("wall_ns", "cpu_ns", "peak_kib"):
                    metrics[name][key].append(steps[name][key])
            image_end = steps["image"]["start_ns"] + steps["image"]["wall_ns"]
            spans = {
                "rtl_to_image": (image_end - steps["synthesis"]["start_ns"], PRODUCTION[1:]),
                "source_to_image": (image_end, PRODUCTION),
                "source_to_checked": (row["elapsed_ns"], steps),
            }
            for name, (wall, included) in spans.items():
                metrics[name]["wall_ns"].append(wall)
                metrics[name]["cpu_ns"].append(sum(steps[k]["cpu_ns"] for k in included))
                metrics[name]["peak_kib"].append(max(steps[k]["peak_kib"] for k in included))
            residual = row["elapsed_ns"] - sum(s["wall_ns"] for s in row["steps"])
            metrics["outside_steps"]["wall_ns"].append(residual)
        result.append(dict(window=window, design=design, count=len(group),
                           metrics={name: {key: distribution(data) for key, data in fields.items()}
                                    for name, fields in metrics.items()}))
    return dict(revision=env["revision"], execution="external_only", manufacturer_comparison="not_comparable",
                reasons=["repository_toolchain", "single_reference", "no_vendor_calibration",
                         "routing_reused_for_replay", "no_hold_or_external_io_signoff"],
                samples=len(rows), groups=result)


def rejections(env, rows):
    """Exercise the real aggregator on altered copies, never on a fabricated passing row."""
    faults = {}

    def reject(name, reason, change):
        context, samples = deepcopy((env, rows))
        change(context, samples)
        try:
            summarize(context, samples)
        except ValueError as error:
            require(str(error) == reason, f"{name}: wrong rejection: {error}")
            faults[name] = reason
        else:
            raise AssertionError(f"accepted {name}")

    def fastest_only(_, samples):
        fastest = min(samples, key=lambda row: row["elapsed_ns"])["case"]["seed"]
        samples[:] = [s for s in samples if s["case"]["seed"] == fastest]

    reject("debug", "build", lambda e, _: e.update(cmake_recipe="Debug"))
    reject("fastest_seed", "sample count", fastest_only)
    reject("no_pnr_sta", "stage list", lambda _, s: s[0]["steps"].pop(2))
    reject("timing_disabled", "tool arguments", lambda _, s: s[0]["steps"][2]["argv"].append("--no-tmdriv"))
    reject("zero_duration", "timeline", lambda _, s: s[0]["steps"][1].update(wall_ns=0))
    reject("truncated_total", "elapsed", lambda _, s: s[0].update(elapsed_ns=1))
    reject("lost_pin", "coverage", lambda _, s: s[0]["quality"].update(setup_endpoints=3))
    reject("bad_frequency", "setup estimate", lambda _, s: s[0]["quality"].update(fmax_mhz=9))
    reject("failed_replay", "failed step", lambda _, s: s[0]["steps"][-1].update(exit_code=1))
    reject("timeout", "failed step", lambda _, s: s[0]["steps"][2].update(timeout=True))
    return faults


def load(directory):
    env = json.loads((directory / "environment.json").read_text())
    rows = [json.loads(line) for line in (directory / "samples.jsonl").read_text().splitlines()]
    return env, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--out", type=new_report, required=True)
    args = parser.parse_args()
    record = summarize(*load(args.directory))
    save_report(args.out, json.dumps(record, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
