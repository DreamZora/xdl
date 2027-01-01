"""F97: hold the voting circuit fixed while changing only the sealed controls."""
from fractions import Fraction
import json

from .rank import ANSWERS, Task, physical_key, margins
from .run import (HERE, SOURCE, SEEDS, check, compile_device, data, edit, fault, implement,
                  locked, production, project, read_image, simulate)

ROOT = "tally/"
CONFIGS = {None: "balanced-3", "usual": "balanced-3", "compact": "area-1", "quick": "timing-2"}


def settings(config, changed=False):
    opt = "timing-3" if changed and config == "quick" else CONFIGS[config]
    source = "project" if config in (None, "usual") else "config"
    return dict(revision="xumi-profile-v1", opt=opt, source=source)


def matrix(dest, kit, files, changed):
    matrix = kit.command(dest, files, "project", "xumi.toml", "--locked", "--matrix")
    check(matrix["status"] == "passed" and matrix["order"] == ["usual", "compact", "quick"], matrix)
    for config, row in matrix["configs"].items():
        check(row["implementation"] == settings(config, changed), row["implementation"])
    return matrix["order"]


def plan(dest, kit, files, config, changed):
    selector = ["--config", config] if config else []
    result = kit.command(dest, files, "project", "xumi.toml", "--locked", "--plan", *selector)
    check(result["implementation"] == settings(config, changed), result["implementation"])
    return result["implementation"]


def changed_mode(text):
    # Only S4 changes truth. The extra mode carries the same pin timing in
    # both corners and the identical single-value arcs as the original.
    text = edit(text, 'name="S4",mode="sprig"', 'name="S4",mode="mirror"')
    sprig = text[text.index("[modes.sprig]"):text.index("[modes.cone]")]
    mirror = sprig.replace("sprig", "mirror").replace("0110", "1001")
    text = edit(text, sprig, sprig + mirror)
    return "".join(line + line.replace("sprig.", "mirror.") if line.startswith("sprig.") else line
                   for line in text.splitlines(keepends=True))


def fixture(design, model, task):
    files = dict(design)
    top = files["count_pair.xum"]
    if task.period != 2000:
        top = edit(top, "2000ps", f"{task.period}ps")
    if task.variant == "hold":
        top = edit(top, "ones relative rising(clk) min 0ps", "ones relative rising(clk) min -102ps")
    if task.variant == "gap":
        model = edit(model, "C4z = [55,328]\n", "")
    if task.variant == "absent":
        model = edit(model, "leaf.comb.PAD.root = [5,14]\n", "")
    if task.variant == "cap":
        model = edit(model, "fingers=64", "fingers=60")
    if task.variant == "wrong":
        model = changed_mode(model)
    files.update({SOURCE: model, "pins.json": (HERE/"tally/pins.json").read_text(), "count_pair.xum": top})
    return files


def crossed(dest, raw, foreign):
    path = dest / "image.bit"
    path.write_bytes(raw)
    (dest / "report.json").write_bytes(foreign)
    decoded = read_image(dest, path, "juniper", "base")
    pair = tuple(decoded["gates"])
    point = Task().physical()[pair]
    info = json.loads(foreign)["optimization"]
    other, = [row for row in info["candidates"] if row["key"] == info["winner"]]
    check(physical_key(other["key"]) != pair, "missed station mismatch")
    check(other["occupied"]["fingers"] != point.used and Fraction(other["area"]) != point.area,
          "missed resource mismatch")
    check(margins(other["slack_ps"]) != point.margin, "missed timing mismatch")
    return dict(values=decoded["values"], from_image=pair, from_report=physical_key(other["key"]))


def tally(kit):
    original = project("tally")
    revised = {**original, "xumi.toml": edit(original["xumi.toml"], "timing-2", "timing-3")}
    kit.run(ROOT+"source", simulate, kit, original)
    locks = []
    for name, suite, changed in (("initial", original, False), ("revised", revised, True)):
        base = ROOT+name+"/"
        full = locked(kit, base+"project", suite)
        if full:
            kit.run(base+"matrix", matrix, kit, full, changed)
            for config in CONFIGS:
                kit.run(base+"plan-"+(config or "root"), plan, kit, full, config, changed)
        else:
            kit.blocked(base+"matrix", base+"project")
        locks.append(locked(kit, base+"production", production(suite)))
    old, new = locks
    files = production(original)
    legacy = {**files, "xumi.toml": files["xumi.toml"].split("[implementation]")[0]}
    model = data("juniper")
    kit.run(ROOT+"device/check", kit.command, {SOURCE: model}, "device", "check", "data")
    kit.run(ROOT+"device/compile", compile_device, kit, {SOURCE: model})

    for seed in SEEDS:
        root = ROOT+str(seed)+"/"

        def run(label, opt, task=Task(), *, design=files, config="quick", **kwargs):
            return kit.run(root+label, implement, kit, fixture(design, model, task), "juniper", seed,
                           opt=opt, task=task, variant=task.variant, config=config, **kwargs)

        if old and new:
            for name, design in (("initial", old), ("revised", new), ("restored", old)):
                for config in CONFIGS:
                    choice = settings(config, name == "revised")
                    run(name+"-"+(config or "root"), choice["opt"], source=choice["source"],
                        config=config, design=design, extra=["--locked"])
            run("locked-override", "area-2", design=old, extra=["--locked"], reject=("E_LOCK", "--opt"))
            run("locked-retry", "timing-2", source="config", design=old, extra=["--locked"],
                retry=root+"locked-override", same_as=root+"initial-quick")
            stale = {**new, "xumi.lock": old["xumi.lock"]}
            run("stale", "timing-3", source="config", design=stale, extra=["--locked"],
                reject=("E_LOCK", "implementation", "quick"))
            run("relocked", "timing-3", source="config", design=new, extra=["--locked"],
                retry=root+"stale", same_as=root+"revised-quick")
        else:
            kit.blocked(root+"locked-cases", ROOT+"production locks")

        for invalid, opt, extra in (("level", "timing-4", []), ("repeated", "area-2", ["--opt", "area-1"])):
            run(invalid, opt, extra=extra, reject=("E_IMPLEMENT",))
            run(invalid+"-restore", "timing-2", source="config", retry=root+invalid)
        run("legacy", None, design=legacy, config=None)
        for opt in ANSWERS:
            run(opt, opt)
            run("tight-"+opt, opt, Task(1580))
            run("only-"+opt, opt, Task(570))
            run("late-"+opt, opt, Task(569), reject=("no eligible candidate", "negative slack"))
            run("restore-"+opt, opt, retry=root+"late-"+opt, same_as=root+opt)
        run("override-retracted", "timing-2", source="config", same_as=root+"timing-2")

        for variant in ("hold", "wrong", "gap", "absent", "cap"):
            reject = ("no eligible candidate", "cold") if variant == "absent" else ()
            run(variant, "timing-3", Task(variant=variant), reject=reject)
            if variant == "cap":
                run("cap-tight", "timing-3", Task(570, "cap"), reject=("no eligible candidate",))
                run("cap-retry", "timing-3", Task(variant="cap"), retry=root+"cap-tight", same_as=root+"cap")
            run(variant+"-restore", "timing-3", same_as=root+"timing-3", retry=root+variant if reject else None)
        k7, k8 = root+"timing-2", root+"timing-3"
        if k8 not in kit.images:
            kit.blocked(root+"faults", k8)
            continue
        raw = kit.images[k8]
        kit.run(root+"wrong-table", fault, raw, "juniper", "wrong", "row 1")
        kit.run(root+"open", fault, raw[:4]+bytes([raw[4] ^ 32]), "juniper", "base", "S incomplete")
        kit.run(root+"short", fault, b"\xf0"+raw[1:], "juniper", "base", "S driver count")
        if k7 in kit.images:
            report = (kit.out / k8 / "delivery/out/report.json").read_bytes()
            kit.run(root+"crossed", crossed, kit.images[k7], report)
        else:
            kit.blocked(root+"crossed", k7)
