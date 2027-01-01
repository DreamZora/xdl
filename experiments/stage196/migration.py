"""D1: two independent data-only targets and their single-edit witnesses."""
import json
import re
import tomllib

from .harness import HERE, PACK, SOURCE, edit, project, readback, require


def rename(text):
    # Reorder records without changing logical address order or package pad names.
    package = tomllib.loads(text)
    ports = {pin for site in package["sites"] for pin in site["pins"]}
    for key in ("sites", "switches"):
        marker = f"{key} = [\n"
        head, tail = text.split(marker)
        rows, rest = tail.split("\n]", 1)
        if key == "sites":
            rows = rows.replace('{name="', '{name="yr_')
        text = head + marker + "\n".join(reversed(rows.splitlines())) + "\n]" + rest
    for name in sorted(ports):
        text = re.sub(rf"\b{re.escape(name)}\b", "yr_" + name, text)
    return text


def connect(text):
    # The enable stays on address pin 0. Pin timing follows the new physical source.
    for old, new in [
        ('from="rib.flower",to="dew"', 'from="q4",to="dew"'),
        ('from="q4",to="tusk"', 'from="rib.flower",to="tusk"'),
        ('inputs = ["tusk","sprig","dew","reed"]', 'inputs = ["dew","sprig","tusk","reed"]'),
        ("a0 = [5,10]", "a0 = [4,9]"), ("a2 = [4,9]", "a2 = [5,10]"),
    ]:
        text = edit(text, old, new)
    return text


def inspect(dest, kit, files, part):
    name = "palm" if part == "iris" else "furrow"
    report = kit.command(dest, files, "device", "inspect", "data",
                         "--site", name, "--bit", "5", "--bit", "6", "--switch", "a0")
    site, first, second, edge = report["matches"]
    require(site["parameters"] == 16 and site["line"] > 0 and site["mode_line"] > 0, site)
    expect = {name} if part == "iris" else {name, "oat"}
    for row in (first, second):
        require({owner["site"] for owner in row["owners"]} == expect, row)
    require(edge["writes"] == [{"bit": 29, "value": True}] and
            edge["to"] == ("dew" if part == "iris" else "opal"), edge)
    return report["matches"]


def prepare(kit, part, text):
    root = "delta/" + part + "/device/"
    files = {SOURCE: text}
    check = kit.run(root+"check", kit.command, files, "device", "check", "data")
    kit.run(root+"inspect", inspect, kit, files, part)
    packaged = kit.run(root+"compile", kit.command, files, "device", "compile", "data", "--out", "out")
    data = {}
    if packaged:
        data[PACK] = (kit.out / root / "compile/work/out/device.pir.json").read_bytes()
        kit.run(root+"handoff", kit.command, data, "device", "check", "data")
        kit.run(root+"truncated", kit.command, {PACK: data[PACK][:-1]},
                "device", "check", "data", reject=("E_DEVICE_DATA", "device.pir.json"))
        kit.run(root+"restored", inspect, kit, data, part)
    else:
        kit.blocked(root+"handoff", root+"compile")
    return data, check


def with_target(files, receipt):
    desc = dict(files)
    desc["xumi.toml"] += "\n[target]\n"
    for role in ("device", "primitive", "toolchain"):
        name = role + ".toml"
        desc["xumi.toml"] += f'{role}="{name}"\n'
        desc[name] = f'schema=1\nkind="{role}"\nname="{role}"\nversion="1.0.0"\n'
    desc["device.toml"] += ("[config]\n" +
                            "".join(f'{k}="{receipt[k]}"\n' for k in ("part", "package", "fabric_sha256")))
    return desc


def device_faults(kit, rye):
    root = "delta/rye/device/"
    for name, old, new, reason in (
        ("row8", "9,5,15,6", "9,5,6", "expected 16 offsets, got 15"),
        ("range", "9,5,15,6", "9,5,32,6", "offset 32 out of range"),
        ("unknown", '"logic", "routing"', '"logix", "routing"', "unknown required capability"),
        ("duplicate", 'name="oat"', 'name="furrow"', "duplicate site"),
        ("cycle", 'address=["opal"', 'address=["crop"', "cycle in local function"),
    ):
        damaged = edit(rye, old, new)
        kit.run(root+name, kit.command, {SOURCE: damaged}, "device", "compile", "data", "--out", "out",
                reject=("E_DEVICE_DATA", reason))
        kit.run(root+name+"-recovered", kit.command, {SOURCE: rye}, "device", "check", "data")


def fault(dest, raw, model, flags=()):
    path = dest / "image.bit"
    path.write_bytes(raw)
    return readback(path, model, flags, damaged=True)


def delta(kit):
    files = project("delta")
    broken = {**files, "delta_probe.xum": edit(files["delta_probe.xum"], "x = hist.x", "x = hist.y")}
    rewrite = files["phase_marks.xum"]
    for signal in ("x", "b"):
        rewrite = edit(rewrite, "a ^ " + signal, f"((a & !{signal}) | (!a & {signal}))")
    rebuilt = {**files, "phase_marks.xum": rewrite}
    for name, variant, options in (("base", files, {}), ("expand", files, dict(early=True)),
                                   ("stale", files, dict(early=True, old=True)),
                                   ("cross", broken, dict(crossed=True)),
                                   ("repair", files, {}), ("equivalent", rebuilt, {})):
        kit.run("delta/source/"+name, kit.source, variant, "delta", **options)

    devices = {p: (HERE / "devices" / p / "device.toml").read_text() for p in ("iris", "rye")}
    device_faults(kit, devices["rye"])
    for part, text in devices.items():
        base = f"delta/{part}/"
        pins = json.loads((HERE / "delta" / (part + ".json")).read_text())
        swapped = dict(pins["pins"])
        swapped["pulse"], swapped["warning"] = swapped["warning"], swapped["pulse"]
        packed, receipt = prepare(kit, part, text)
        other = rename(text)
        bound = None
        if receipt:
            target = with_target(files, receipt)
            created = kit.run(base+"lock", kit.lock, target)
            if created:
                bound = {**target, "xumi.lock": (kit.out / base / "lock" / created).read_bytes()}

        for seed in (1, 7, 41):
            root = f"{base}{seed}/"
            key = root+"base"
            def run(name, *, data=None, board=pins, design=files, config="nominal", **kwargs):
                supplied = {SOURCE: text} if data is None else data
                inputs = {**design, **supplied, "pins.json": json.dumps(board)}
                return kit.run(root+name, kit.produce, inputs, part, seed, config, **kwargs)

            run("base")
            if packed:
                run("packed", data=packed, same_as=key)
            else:
                kit.blocked(root+"packed", base+"device/compile")
            run("expand", config="anticipate", flags=["--early"], same_as=key,
                different_bit=6 if part == "iris" else 9)
            run("revert", same_as=key)
            run("swap", board={**pins, "pins": swapped}, flags=["--swap"],
                same_as=key, different_bit=24)
            run("pins-restored", same_as=key)
            run("equivalent", design=rebuilt, same_as=key)
            run("renamed", data={SOURCE: other}, same_as=key)
            if bound:
                run("stale-lock", data={SOURCE: other}, design=bound, extra=["--locked"],
                    reject=("fabric_sha256",))
                run("lock-restored", design=bound, extra=["--locked"], same_as=key)
            else:
                kit.blocked(root+"stale-lock", base+"lock")
            run("wrong-part", data={SOURCE: devices["rye" if part == "iris" else "iris"]},
                reject=("part/package mismatch",))
            run("wrong-package", board={**pins, "package": "split"}, reject=("part/package mismatch",))
            if part == "iris":
                run("same-name", data={SOURCE: connect(text)}, flags=["--repin"])
                if key in kit.images:
                    kit.run(root+"old-order", fault, kit.images[key], part, ["--repin"])
                else:
                    kit.blocked(root+"old-order", key)
            else:
                conflict = edit(text, "19,16,18,6", "19,16,18,5")
                run("collision", data={SOURCE: conflict},
                    reject=("row 7", "5", "furrow", "oat"))
            run("restored", same_as=key)
            if key in kit.images:
                damaged = bytearray(kit.images[key])
                damaged[1] ^= 32 if part == "iris" else 4
                kit.run(root+"flip5", fault, damaged, part)
            else:
                kit.blocked(root+"flip5", key)
