"""Isolate the kit, record the trial, decode, then (and only then) reconcile native outputs."""
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import tomllib

from experiments.stage133bind.sandbox import isolate
from ..harness import Kit, SOURCE, PACK, emit, edit
from .decode import check
from .rank import Task, audit_selection, check_paths

HERE = Path(__file__).resolve().parent
SEEDS = (1, 7, 41)
OUT = "/delivery/out"


def project(folder):
    return {p.name: p.read_text() for p in (HERE / folder).iterdir()
            if p.name == "xumi.toml" or p.suffix in (".xum", ".jsonl")}


def production(files):
    # Leave the public simulation suite on the test side of the boundary too.
    # Build an implementation lock for exactly this manifest, never reuse a test lock.
    manifest = files["xumi.toml"]
    tests, = (line for line in manifest.splitlines(keepends=True) if line.startswith("tests = "))
    pure = {name: text for name, text in files.items() if not name.endswith(".jsonl")}
    pure["xumi.toml"] = edit(manifest, tests, "")
    return pure


def data(part):
    return (HERE / "devices" / part / "device.toml").read_text()


def simulate(dest, kit, files):
    manifest = tomllib.loads(files["xumi.toml"])
    suite, = manifest["tests"].values()
    args = [manifest["source"], "--sim", suite, "--engine", kit.engine]
    for lib in manifest["libs"]:
        args += ["--lib", lib]
    rows = list(map(json.loads, kit.invoke(dest, files, args).splitlines()))
    end = rows.pop()
    want = [json.loads(line)["expect"] for line in files[suite].splitlines()]
    check(end == dict(status="ok", engine=kit.engine, checked=len(want), samples=len(want)), end)
    for i, (row, expected) in enumerate(zip(rows, want, strict=True), 1):
        check(row["sample"] == i and row["after"] == expected, (i, row, expected))
    return end


def locked(kit, key, files):
    path = kit.run(key, kit.lock, files)
    if path:
        return {**files, "xumi.lock": (kit.out / key / path).read_bytes()}


def publish(dest, kit, files, args, reject=(), retry=None):
    # Use a shared, initially empty publication mount for a rejection and its
    # retry. Even an unexpected staging file is evidence; don't erase it.
    delivery = (kit.out / retry if retry else dest) / "delivery"
    if not retry:
        delivery.mkdir()
    check(not list(delivery.iterdir()), ("not an empty recovery target", delivery))
    work = dest / "work"
    work.mkdir()
    for name, content in files.items():
        path = work / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
    emit(dest / "command.json", dict(argv=["/xumi", *args, "--out", OUT], required_error=reject,
                                     mount=str(delivery.relative_to(kit.out))))
    cmd = [*isolate(kit.exe, work), "--bind", delivery.resolve(), "/delivery",
           "/xumi", *args, "--out", OUT]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    emit(dest / "process.json", dict(exit=result.returncode, stdout=result.stdout, stderr=result.stderr))
    message = result.stderr.strip()
    if reject:
        check(result.returncode == 1 and not result.stdout and not list(delivery.iterdir())
              and all(fragment in message for fragment in reject),
              (reject, result.returncode, message[:1200]))
        return message, None
    check(result.returncode == 0, (args, result.returncode, message[:1300]))
    return result.stdout, delivery / "out"


def compile_device(dest, kit, files, reject=(), retry=None):
    response, bundle = publish(dest, kit, files, ["device", "compile", "data"], reject, retry)
    if reject:
        return response
    packed = json.loads((bundle / "device.pir.json").read_bytes())
    check(packed["source"] == files[SOURCE], "wrong source in package")
    return json.loads(response)


def read_image(dest, path, part, variant, damage=None):
    cmd = [sys.executable, "-B", "-m", "experiments.stage196.fresh.decode", str(path), part, variant]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    emit(dest / "reader.json", dict(argv=cmd, exit=result.returncode, stdout=result.stdout,
                                    stderr=result.stderr))
    if damage:
        check(result.returncode == 1 and "ValueError: " + damage in result.stderr,
              (damage, result.returncode, result.stderr[-500:]))
        return result.stderr.splitlines()[-1]
    check(result.returncode == 0, result.stderr[-900:])
    return json.loads(result.stdout)


def fault(dest, raw, part, variant, expected):
    image = dest / "image.bit"
    image.write_bytes(raw)
    return read_image(dest, image, part, variant, expected)


def reconcile(bundle, device, report, decoded):
    cells = json.loads((bundle / "circuit.json").read_bytes())["cells"]
    layout = json.loads((bundle / "layout.json").read_bytes())
    signals = {}
    placed = {}
    for cell, site_id in zip(cells, layout["sites"], strict=True):
        site = device["sites"][site_id]
        if "pad" in site:
            name = cell["name"]
            check(decoded["pins"][name] == site["pad"], (name, site))
            kind = "clock" if name == "clk" else "output" if name in ("ones", "twos", "unlock", "alarm") else "input"
            check(cell["kind"] == kind, cell)
        else:
            name = site["name"].removeprefix("z_")
            truth = decoded["functions"][name]
            if isinstance(truth, list):
                check(cell["kind"] == "lut" and cell["params"] == truth, (name, truth, cell))
            else:
                check(cell["kind"] == truth, (name, truth, cell))
        check(name not in placed, ("reused site", name))
        placed[name] = cell
        if cell["outputs"]:
            signals[cell["outputs"]["O"]] = name
    check(set(placed) == set(decoded["pins"]) | set(decoded["gates"]), list(placed))
    primary = "x" if device["part"] == "juniper" else "ticket"
    sides = ("y", "y") if device["part"] == "juniper" else ("blocked", "beam")
    outputs = ("ones", "twos") if device["part"] == "juniper" else ("unlock", "alarm")
    for i, (out, gate) in enumerate(zip(outputs, decoded["gates"], strict=True)):
        inputs = placed[gate]["inputs"]
        check([signals[inputs[pin]] for pin in ("I0", "I1")] == [primary, sides[i]], inputs)
        check(signals[placed[out]["inputs"]["I"]] == gate, (out, gate))
    actual = {}
    for net, steps in layout["routes"].items():
        if not steps:
            continue
        names = []
        for wire, index in steps:
            source = device["wires"][wire]
            edge = [e for e in device["switches"] if e["from"] == source][index]
            names.append(edge["name"].removeprefix("z_"))
        actual[signals[int(net)]] = sorted(names)
    expected = {k: sorted(v) for k, v in decoded["edges"].items()}
    check(actual == expected, (actual, expected))
    if device["part"] == "reed":
        taps = [e for e in report["device_bindings"]["switches"] if e["name"].removeprefix("z_") in actual["ticket"]]
        check(len(taps) == 2 and len({e["share"] for e in taps}) == decoded["tap"]
              and all(list(e["claims"].values()) == [1] for e in taps), taps)
    check(report["resources"] == Counter(cell["kind"] for cell in cells)
          and report["switches"] == sum(map(len, actual.values())), report["resources"])
    return cells


def implement(dest, kit, files, part, seed, *, variant="base", config=None, opt=None, source="cli",
              task=Task(), extra=(), reject=(), retry=None, same_as=None, receipt=None):
    args = ["implement", "xumi.toml", "--device-data", "data", "--pins", "pins.json", "--seed", str(seed)]
    if config:
        args += ["--config", config]
    if opt and source == "cli":
        args += ["--opt", opt]
    response, bundle = publish(dest, kit, files, [*args, *extra], reject, retry)
    if reject:
        if "no eligible candidate" in response:
            view = kit.command(dest / "explain", {"failure.log": response},
                               "device", "inspect", "--report", "failure.log")
            raw = response.splitlines()[-1].removeprefix("E_IMPLEMENT: no eligible candidate: ")
            return audit_selection(task, opt, json.loads(raw), view["selection"])
        return response

    image = bundle / "image.bit"
    decoded = read_image(dest, image, part, variant)
    raw = image.read_bytes()
    kit.images[str(dest.relative_to(kit.out))] = raw
    if same_as:
        check(raw == kit.images[same_as], ("different image", same_as, raw.hex()))
    if part != "juniper":
        answers = {"reed": {"pins": "d5de", "logic": "d1ee", "function": "75ee"},
                   "kelp": {"pins": "d8fd", "logic": "f8fb", "function": "f8fb"}}
        check(raw.hex() == answers[part].get(variant, "d5ee" if part == "reed" else "d8fb"),
              (part, variant, raw.hex()))
    device = tomllib.loads(files[SOURCE] if SOURCE in files else json.loads(files[PACK])["source"])
    report = json.loads((bundle / "report.json").read_bytes())
    if receipt is not None:
        # Renaming and reordering should not change the image. Check the
        # actual declaration identity before crediting that comparison.
        check(report["data_sha256"]["device.toml"] == receipt["fabric_sha256"],
              (part, variant, "different declaration from device check"))
    check(report == json.loads(response) and report["implementation"] == "native"
          and report["seed"] == seed and report["board"] == "not_run"
          and report["part"] == device["part"] == part and report["package"] == device["package"]
          and report["revision"] == device["revision"] and report["config"] == config
          and report["pins"] == json.loads(files["pins.json"])["pins"] == decoded["pins"]
          and report["timing"] == "not_verified" and report["image_bytes"] == len(raw)
          and report["unknown_switch_delays"] == 0, "receipt, pins or task mismatch")
    cells = reconcile(bundle, device, report, decoded)
    view = kit.command(dest / "explain", {"receipt": response}, "device", "inspect", "--report", "receipt")
    result = dict(image=raw.hex(), decoded=decoded, resources=report["resources"],
                  mapping=report["mapping"], project=report["project"], seed=seed, config=config,
                  coverage=report["timing_analysis"]["coverage"])
    if part == "juniper":
        result["paths_ps"] = check_paths(task, tuple(decoded["gates"]), report, cells)
    if opt:
        info = report["optimization"]
        check(info["source"] == view["selection"]["source"] == source and info["opt"] == opt, (source, opt))
        result.update(opt=opt, source=source, ranking=audit_selection(task, opt, info, view["selection"], decoded))
    else:
        check(view["selection"] is None, "unexpected implicit selection")
    return result
