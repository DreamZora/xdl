"""Native implementation, independent per-image replay and subsequent reconciliation."""
from collections import Counter
from fractions import Fraction
import json
import subprocess
import sys
import tomllib

from ...fresh.run import SOURCE, edit, emit, publish
from .decode import BANKS, PADS, check
from .rank import FIRST, SECOND, Task, audit, audit_paths, rank


def inputs(design, task):
    data = design[SOURCE]
    if task.capacity != 50:
        data = edit(data, "fins = 50", f"fins = {task.capacity}")
    if task.hold != 7:
        data = edit(data, "cup.hold.sip = 7", f"cup.hold.sip = {task.hold}")
    if task.gap:
        data = edit(data, "tip4 = [25, 100]", "tip4 = {max = 100}")
    budgets = edit(design["head.xumt"], "max 100ps", f"max {task.budget}ps")
    return {**design, SOURCE: data, "head.xumt": budgets}


def read_image(dest, image, fault=None):
    cmd = [sys.executable, "-B", "-m", __package__+".decode", str(image)]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    emit(dest/"reader.json", dict(argv=cmd, exit=result.returncode, stdout=result.stdout, stderr=result.stderr))
    if fault:
        check(result.returncode == 1 and "ValueError: "+fault in result.stderr, (fault, result.stderr))
        return result.stderr.splitlines()[-1]
    check(result.returncode == 0, result.stderr)
    return json.loads(result.stdout)


def corrupt(dest, actual, fault):
    child = dest/"damaged"
    child.mkdir()
    raw = bytearray(actual)
    index, replacement, error = {
        "table": (2, raw[2] ^ 4, "event 9:"),
        "open": (6, raw[6] & ~8, "disconnected pour"),
        "short": (5, raw[5] | 4, "bad bus selection"),
        "dominated": (5, 1, None),
    }[fault]
    raw[index] = replacement
    (child/"image.bit").write_bytes(raw)
    result = read_image(child, child/"image.bit", error)
    points, front = rank(Task(), "balanced-2")
    if not error:
        pair = tuple(result["pair"])
        check(pair == (2, 1) and pair not in front and points[1, 2].dominates(points[pair])
              and points[pair].timing == Fraction(916, 2000), ("missed bad selection", pair))
        result = dict(pair=pair, dominated_by=[1, 2], delay_ps=916)
    raw[index] = actual[index]
    (dest/"image.bit").write_bytes(raw)
    restored = read_image(dest, dest/"image.bit")
    check(tuple(restored["pair"]) == front[0] and raw == actual, "restoration mismatch")
    return dict(detected=result, restored=raw.hex())


def reconcile(bundle, device, report, decoded):
    cells = json.loads((bundle/"circuit.json").read_bytes())["cells"]
    layout = json.loads((bundle/"layout.json").read_bytes())
    placed = {device["sites"][site]["name"]: cell
              for site, cell in zip(layout["sites"], cells, strict=True)}
    roles = dict(whistle="clock", intake="input", vent="output", bay="output",
                 cistern="dff", well="dff")
    bank = decoded["bank"]
    roles[bank] = "lut"
    check(len(cells) == 7 and {site: c["kind"] for site, c in placed.items()} == roles
          and report["resources"] == Counter(roles.values()), ("placement or counts", placed))
    names = dict(whistle="clk", intake="ink", vent="echo", bay="solid", cistern=FIRST, well=SECOND)
    for site, name in names.items():
        check(placed[site]["name"] == name, (site, name, placed[site]))
    wires = {}
    for site, cell in placed.items():
        for net in cell["outputs"].values():
            check(net not in wires, ("multiple drivers", net))
            wires[net] = site
    wants = {
        "cistern": {"D": "intake", "CLK": "whistle"}, "well": {"D": "cistern", "CLK": "whistle"},
        bank: {"I0": "cistern", "I1": "well"}, "vent": {"I": "well"}, "bay": {"I": bank},
    }
    for site, want in wants.items():
        check({k: wires[v] for k, v in placed[site]["inputs"].items()} == want, (site, placed[site]))
    check(placed[bank]["params"] == [decoded["truth"][k] for k in (0, 2, 1, 3)], placed[bank])
    nets = {}
    for n, hops in layout["routes"].items():
        edges = []
        for wire, index in hops:
            source = device["wires"][wire]
            edge = [s for s in device["switches"] if s["from"] == source][index]
            edges.append(edge["name"])
        site = wires[int(n)]
        nets[names[site] if site in ("whistle", "intake") else site] = sorted(edges)
    check(nets == decoded["nets"] and report["switches"] == 9, ("routes", nets, decoded["nets"]))
    return cells


def implement(dest, kit, files, seed, opt, task=Task(), *, config="inspection", source="cli",
              reject=(), retry=None, same=None, extra=()):
    args = ["implement", "xumi.toml", "--device-data", "data", "--pins", "pins.json", "--seed", str(seed)]
    if config:
        args.extend(["--config", config])
    if source == "cli" and opt:
        args.extend(["--opt", opt])
    if "xumi.lock" in files:
        args.append("--locked")
    response, bundle = publish(dest, kit, inputs(files, task), [*args, *extra], reject, retry)
    if "xumi.lock" in files:
        check((dest/"work/xumi.lock").read_bytes() == files["xumi.lock"], "changed lock")
    if reject:
        if "no eligible candidate" not in response:
            return response.splitlines()[0]
        inspect = kit.command(dest/"inspect", {"error": response}, "device", "inspect", "--report", "error")
        raw = response.splitlines()[-1].removeprefix("E_IMPLEMENT: no eligible candidate: ")
        return audit(task, opt, json.loads(raw), inspect["selection"])

    image = bundle/"image.bit"
    decoded = read_image(dest, image)
    pair = tuple(decoded["pair"])
    raw = image.read_bytes()
    kit.images[str(dest.relative_to(kit.out))] = raw
    if same:
        check(raw == kit.images[same], ("withdrawal differs", same, raw.hex()))
    report = json.loads((bundle/"report.json").read_bytes())
    device = tomllib.loads(files[SOURCE])
    check(report == json.loads(response) and report["implementation"] == "native"
          and report["config"] == config and report["seed"] == seed and report["pins"] == PADS
          and report["timing"] == "not_verified" and report["board"] == "not_run"
          and report["image_bytes"] == 7
          and all(report[k] == device[k] for k in ("part", "package", "revision")), "receipt mismatch")
    cells = reconcile(bundle, device, report, decoded)
    budgets = {x["port"]: (x["edge"], Fraction(x["min_ns"])*1000, Fraction(x["max_ns"])*1000)
               for x in report["constraints"]["io_budgets"]}
    check(budgets == {"ink": ("rising", 80, 120), "echo": ("rising", -25, 90),
                      "solid": ("falling", -30, task.budget)}, budgets)
    paths = audit_paths(report["timing_analysis"]["scenarios"], task, cells, pair)
    inspect = kit.command(dest/"inspect", {"report": response}, "device", "inspect", "--report", "report")
    selection = inspect["selection"]
    result = dict(image=raw.hex(), pair=pair, paths=paths, seed=seed, config=config,
                  instances={FIRST: "cistern", SECOND: "well", "judge.covered": BANKS[pair[0]]},
                  resources=report["resources"], fins=decoded["fins"], line=decoded["line"])
    if opt:
        info = report["optimization"]
        check(info["source"] == selection["source"] == source and info["opt"] == opt, (source, opt))
        result.update(profile=opt, source=source, ranking=audit(task, opt, info, selection, decoded))
    else:
        check(selection is None and not report.get("optimization"), "implicit optimization")
    return result
