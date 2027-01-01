"""Implement entire toll and alarm systems in isolation; replay from the published bytes."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import shutil
import subprocess
import traceback

from experiments.evidence_output import save_report
from experiments.stage133bind.sandbox import libs
from experiments.stage175.native.run import implement
from experiments.stage175.native.verify import require
from . import crossbar, model, oracle, physical

HERE = Path(__file__).resolve().parent
PARTS = {"ice40": "hx8k-ct256", "gatemate": "ccgm1a1-fbga324"}
PROFILES = tuple(f"{policy}-{n}" for policy in ("area", "balanced", "timing") for n in (1, 2, 3))
SEEDS = (1, 7, 41)


def save(path, obj):
    save_report(path, json.dumps(obj, indent=2) + "\n")


def cases(family):
    for top in ("toll", "alarm"):
        for seed in ((1,) if family == "model" else SEEDS):
            for width in ((2, 10, 15, 19) if family == "model" and top == "alarm" else (2,)):
                for name in ("default", "hand"):
                    yield top, seed, width, name
                if seed == 1:
                    for name in PROFILES:
                        yield top, seed, width, name
                    if width == 2:
                        variants = ("gap", "recovered") if family == "model" else ("fault", "recovered")
                        for name in variants:
                            yield top, seed, width, name


def inputs(row, family, top, width):
    folder = row / "input"
    folder.mkdir()
    for source in (HERE / top).iterdir():
        if source.suffix in (".xum", ".xumt", ".toml"):
            shutil.copyfile(source, folder / source.name)
    if family == "model":
        save(folder / "pins.json", crossbar.board(width))
    else:
        part = PARTS[family].split("-")[0]
        shutil.copyfile(HERE / f"{part}.json", folder / "pins.json")
    if row.name == "fault":
        filename, old, new = {
            "toll": ("toll.xum", "express = box.tag", "express = data"),
            "alarm": ("detector.xum", "previous & data", "data"),
        }[top]
        src = folder / filename
        original = src.read_text()
        require(original.count(old) == 1, ("fault location", filename))
        src.write_text(original.replace(old, new))
    config = None
    if row.name == "hand":
        config = "hand" if width == 2 else f"hand{width}"
    elif width > 2:
        config = f"w{width}"
    return config


def produce_model(xumi, data, row, flags, reject):
    output = row / "delivery"
    output.mkdir()
    command = ["bwrap", "--unshare-all", "--die-with-parent", "--clearenv", "--tmpfs", "/tmp",
               "--ro-bind", xumi, "/xumi", *libs([xumi]), "--ro-bind", data, "/device",
               "--ro-bind", row / "input", "/input", "--chdir", "/input", "--bind", output, "/out",
               "/xumi", "implement", "xumi.toml", *flags, "--device-data", "/device",
               "--pins", "pins.json", "--seed", "1", "--out", "/out/chip"]
    result = subprocess.run(command, capture_output=True, text=True, timeout=240)
    save_report(row / "stderr", result.stderr)
    if reject:
        require(result.returncode == 1 and not result.stdout and not any(output.iterdir()),
                ("unexpected rejection result", result.returncode, result.stderr[:512]))
        return result.stderr
    require(result.returncode == 0, ("model implementation", result.returncode, result.stderr[:1500]))
    (output / "chip").rename(row / "chip")


def receipt(row, top, seed, width, config):
    def read(name):
        return json.loads((row / "chip" / name).read_bytes())

    report = read("report.json")
    assignments = json.loads((row / "input/pins.json").read_bytes())
    for key, value in dict(**assignments, implementation="native", top=top, status="ok",
                           seed=seed, config=config, board="not_run").items():
        require(report[key] == value, (key, value, report[key]))
    cells, sites = read("circuit.json")["cells"], read("layout.json")["sites"]
    usage = Counter(cell["kind"] for cell in cells)
    require(report["resources"] == usage and usage["dff"] == width + 2 and usage["lut"] > 0,
            ("resources", usage))
    constraints = report["constraints"]
    clock, = constraints["clocks"]
    require(clock["period_ns"] == "100" and not constraints["unconstrained_io"], constraints)
    budget = {v["port"]: v for v in constraints["io_budgets"]}
    require(budget["rst"]["register_bits"] == width + 2 and budget["total"]["width"] == width, budget)
    registers = {cell["name"]: site for cell, site in zip(cells, sites, strict=True)
                 if cell["kind"] == "dff"}
    if top == "toll":
        expected = {"box.full", "box.kind", "ledger.earned[0]", "ledger.earned[1]"}
    else:
        expected = {"sensor.raised", "sensor.previous"} | {f"recorder.samples[{i}]" for i in range(width)}
    require(registers.keys() == expected, (registers, expected))
    require(set(report["sources"]) == {p.name for p in (row / "input").glob("*.xum")}, "sources")
    return dict(register_sites=registers, resources=usage, switches=report["switches"],
                image_bytes=report["image_bytes"], revision=report["revision"])


def run(xumi, family, data, row, top, seed, width):
    config = inputs(row, family, top, width)
    opt = row.name if row.name in PROFILES else None
    if family == "model" and row.name in ("gap", "recovered"):
        opt = "timing-3"
    flags = ["--config", config] if config else []
    if opt:
        flags += ["--opt", opt]
    save(row / "request.json", dict(project=top, seed=seed, flags=flags, device=data.name))
    if family == "model":
        reason = "no available dff site" if width > 18 else "missing hold" if row.name == "gap" else None
        message = produce_model(xumi, data, row, flags, reason)
    else:
        reason = "no early/late timing scenarios" if opt else None
        message = implement(xumi, data, row / "input", "xumi.toml", row / "chip", seed,
                            *flags, reject=bool(reason))
        if message:
            save_report(row / "stderr", message)
    if reason:
        require("E_IMPLEMENT" in message and reason in message, (reason, message[:1000]))
        return dict(status="rejected", reason=reason, published=False)

    events = oracle.journal(top, width)
    save(row / "journal.json", events)
    if family == "model":
        analysis = model.audit(row, width, events, opt)
    else:
        analysis = physical.audit(data, row, seed, top, events)
    evidence = receipt(row, top, seed, width, config)
    if row.name in ("fault", "recovered"):
        ref = "timing-3" if family == "model" else "default"
        original = (row.parent / ref / "chip/image.bit").read_bytes()
        require(((row / "chip/image.bit").read_bytes() == original) == (row.name == "recovered"),
                ("unexpected image", row))
    if row.name == "fault":
        return dict(status="fault_detected", **analysis, **evidence)
    return dict(status="replayed", **oracle.totals(events), **analysis, **evidence)


def comparison(results, family):
    # Keep failures in the planned denominator. Count publication separately
    # from full acceptance, and never include a negative case in a route rate.
    groups = defaultdict(Counter)
    changes = {}
    for key, result in results.items():
        system, seed, variant = key.split("/")
        if (system == "alarm-19" or variant in ("gap", "recovered", "fault")
                or (family != "model" and variant in PROFILES)):
            continue
        group = groups[system]
        group["scheduled"] += 1
        group["published"] += int(result["published"])
        group["replayed"] += int(result["status"] == "replayed")
        original = results[f"{system}/{seed}/default"]
        if variant == "default" or original["status"] != "replayed" or result["status"] != "replayed":
            continue
        delta = dict(lut=result["resources"]["lut"] - original["resources"]["lut"],
                     switches=result["switches"] - original["switches"],
                     moved_registers=[name for name, site in result["register_sites"].items()
                                      if site != original["register_sites"][name]])
        if family == "model":
            delta["slack_ps"] = {kind: ps - original["worst_ps"][kind]
                                 for kind, ps in result["worst_ps"].items()}
        changes[key] = delta
    return dict(positive_cases=groups, versus_same_seed_default=changes)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("family", choices=[*PARTS, "model"])
    parser.add_argument("out", type=Path)
    parser.add_argument("--compare", action="store_true", help="check device diff on replayed instance placements")
    args = parser.parse_args()
    xumi = args.xumi.resolve(strict=True)
    out = args.out.absolute()
    out.mkdir()
    if args.family == "model":
        data = out / "crossbar"
        crossbar.generate(data)
        crossbar.generate(out / "gap", omit_hold=True)
    else:
        data = Path(os.environ["DATA_ROOT"]) / PARTS[args.family]

    results = {}
    for top, seed, width, name in cases(args.family):
        key = f"{top}-{width}/{seed}/{name}"
        row = out / key
        row.mkdir(parents=True)
        print(key, flush=True)
        try:
            device = out / "gap" if name == "gap" else data
            result = run(xumi, args.family, device, row, top, seed, width)
        except Exception as error:
            save_report(row / "failure.log", traceback.format_exc())
            result = dict(status="failed", reason=str(error)[:1000])
            print(result, flush=True)
        result["published"] = (row / "chip/image.bit").is_file()
        save(row / "result.json", result)
        results[key] = result

    counts = Counter(r["status"] for r in results.values())
    save(out / "summary.json", dict(family=args.family, board="not_run", counts=counts,
                                    **comparison(results, args.family), cases=results))
    print(dict(counts), flush=True)
    require(not counts["failed"], [k for k, r in results.items() if r["status"] == "failed"])
    if args.compare:
        from experiments.stage195.compare.instances import compare
        compare(xumi, data, args.family, out, results, SEEDS)


if __name__ == "__main__":
    main()
