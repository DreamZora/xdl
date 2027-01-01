"""F96: exchange, alter and restore the two sealed targets."""
import json
import re
import tomllib

from ..migration import with_target
from .run import (HERE, PACK, SEEDS, SOURCE, check, compile_device, data, edit, fault,
                  implement, locked, production, project, simulate)


def rename(text):
    doc = tomllib.loads(text)
    names = set(doc["wires"] + doc["resources"]) | set(doc["modes"]) | set(doc.get("pools", {}))
    for site in doc["sites"]:
        names |= set(site["pins"]) | {site["name"]}
    for edge in doc["switches"]:
        names.add(edge["name"])
        if "share" in edge:
            names.add(edge["share"])
    for mode in doc["modes"].values():
        names.update(node["name"] for node in mode.get("nodes", []))
    return re.sub(r"\b\w+\b", lambda m: "z_" + m[0] if m[0] in names else m[0], text)


def reorder(text):
    doc = tomllib.loads(text)
    for name in ("wires", "resources"):
        values = doc[name]
        before = next(line for line in text.splitlines() if line.startswith(name+" = "))
        text = edit(text, before, name + " = " + json.dumps(values[::-1]))
    for name in ("sites", "switches"):
        rows = text.split(name + " = [\n", 1)[1].split("\n]", 1)[0]
        text = edit(text, rows, "\n".join(reversed(rows.splitlines())))
    return text


def inspect(dest, kit, files, part, variant):
    z = "z_" if variant == "rename" else ""
    reed = part == "reed"
    site, edge, first, shared = ("rush", "rod", "2", "15") if reed else ("stipe", "deep", "3", "5")
    result = kit.command(dest, files, "device", "inspect", "data", "--site", z+site, "--switch", z+edge,
                         "--bit", first, "--bit", shared)
    cell, branch, table, control = result["matches"]
    text = files[SOURCE] if SOURCE in files else json.loads(files[PACK])["source"]
    lines = text.splitlines()
    check(cell["site"] == z+site and branch["switch"] == z+edge, (cell, branch))
    for row, name in ((cell, site), (branch, edge)):
        check(f'name="{z+name}"' in lines[row["line"] - 1], row)
    mode = z + ("braid" if reed else "ray")
    check(cell["mode"] == mode and cell["mode_line"] > 0 and
          cell["ports"]["I0"]["pin"] == z + ("near" if reed else "fin") and
          cell["ports"]["I0"]["wire"] == z + ("iris" if reed else "tn"), cell)
    if reed:
        order = ["far", "near"] if variant != "function" else ["near", "far"]
        check(cell["function"]["nodes"][0]["address"] == [z+p for p in order], cell)
        check(branch["claims"] == {z+"tap": 1} and branch["share"] == z+"north", branch)
    else:
        check(cell["function"]["truth"] == ("0110" if variant == "function" else "0111"), cell)
    check((branch["from"], branch["to"], branch["delay_ps"], branch["invert"]) ==
          ((z+"red", z+"iris", 11, False) if reed else (z+"spine", z+"tn", 15, True)), branch)
    check(branch["writes"] == [dict(bit=8, value=True)], branch)
    owner, = table["owners"]
    check(owner["site"] == z+("rush" if reed else "blade") and owner["value_if_one"] != reed
          and owner["parameter"] == (2 if reed and variant == "function" else 1), owner)
    actual = {o["switch" if reed else "site"]: o["value"] for o in control["owners"]}
    expected = {"plume": False, "tuft": variant == "conflict"} if reed else {"frond": False, "stipe": True}
    check(actual == {z+k: v for k, v in expected.items()} and control["default"] == reed, control)
    return result["matches"]


def compare(dest, part, source, compiled, replayed, before, after):
    counts = (12, 8, 7) if part == "reed" else (13, 9, 8)
    check(before == after and before, "handoff changed site, switch or ownership")
    for receipt in (source, compiled, replayed):
        check(receipt["part"] == part and receipt["revision"] == "field-1" and receipt["bits"] == 16
              and (receipt["wires"], receipt["sites"], receipt["switches"]) == counts, receipt)
        check(receipt["fabric_sha256"] == source["fabric_sha256"], "changed declaration identity")
    return dict(counts=counts, matched=True)


def package(kit, part, text, variant):
    key = f"passage/{part}/device/{variant}/"
    files = {SOURCE: text}
    receipt = kit.run(key+"check", kit.command, files, "device", "check", "data")
    before = kit.run(key+"inspect", inspect, kit, files, part, variant)
    compiled = kit.run(key+"compile", compile_device, kit, files)
    if not compiled:
        kit.blocked(key+"handoff", key+"compile")
        return None, receipt
    packed = (kit.out / key / "compile/delivery/out/device.pir.json").read_bytes()
    replayed = kit.run(key+"receive", kit.command, {PACK: packed}, "device", "check", "data")
    after = kit.run(key+"received-query", inspect, kit, {PACK: packed}, part, variant)
    kit.run(key+"handoff", compare, part, receipt, compiled, replayed, before, after)
    if variant == "base":
        old = b'"revision":"field-1"'
        # The binding section carries the same revision. Change only the derived device.
        damaged = packed.replace(old, b'"revision":"altered"', 1)
        check(json.loads(damaged)["device"]["revision"] == "altered", "device revision edit")
        for label, raw, reason in (("revision", damaged, "device: canonical"),
                                   ("truncated", packed.rstrip()[:-1], "device.pir.json")):
            kit.run(key+label, kit.command, {PACK: raw}, "device", "check", "data",
                    reject=("E_DEVICE_DATA", reason))
            kit.run(key+label+"-restore", inspect, kit, {PACK: packed}, part, variant)
    return packed, receipt


def damaged_device(kit):
    text = data("reed")
    bad = {
        "unknown": (edit(text, '["logic"', '["cold_spare", "logic"'), "cold_spare"),
        "short": (edit(text, "3,0,2,1", "3,0,2"), "expected 4 offsets"),
        "truncated": (text.rsplit("delay_ps=", 1)[0]+"delay_ps=", "device.toml"),
        "duplicate": (edit(text, "bits = 16", "bits = 16\nbits = 16"), "bits"),
        "range": (edit(text, "bit=13", "bit=16"), "configuration bit 16"),
        "cycle": (edit(text, 'input="vein"', 'input="flip"'), "cycle"),
    }
    for name, (source, reason) in bad.items():
        key = "passage/reed/bad/" + name
        reject = ("E_DEVICE_DATA", reason)
        kit.run(key+"-check", kit.command, {SOURCE: source}, "device", "check", "data", reject=reject)
        kit.run(key, compile_device, kit, {SOURCE: source}, reject=reject)
        kit.run(key+"-restore", compile_device, kit, {SOURCE: text}, retry=key)
    conflict = edit(text, "bit=14,value=true},{bit=15,value=false", "bit=14,value=true},{bit=15,value=true")
    kit.run("passage/reed/bad/conflict", inspect, kit, {SOURCE: conflict}, "reed", "conflict")
    return conflict


def passage(kit):
    files = project("passage")
    altered = dict(files)
    altered["discrepancy.xum"] = edit(files["discrepancy.xum"], "ticket ^ beam", "ticket | beam")
    lines = files["passage.jsonl"].splitlines()
    for i in (5, 7):
        lines[i] = edit(lines[i], '"alarm":0', '"alarm":1')
    altered["passage.jsonl"] = "\n".join(lines) + "\n"
    for name, design in (("original", files), ("logic", altered), ("restored", files)):
        kit.run("passage/source/"+name, simulate, kit, design)
    files, altered = production(files), production(altered)
    conflict = damaged_device(kit)
    for part in ("reed", "kelp"):
        key = f"passage/{part}/"
        text = data(part)
        board = json.loads((HERE / "passage" / (part+".json")).read_text())
        pins = dict(board["pins"])
        reed = part == "reed"
        if reed:
            function = edit(text, 'address=["far","near"]', 'address=["near","far"]')
            split = edit(text, 'bit=9,value=true}],claims={tap=1},share="north"',
                         'bit=9,value=true}],claims={tap=1},share="south"')
            variants = {"conflict": (conflict, ("configuration bit 15",)),
                        "overload": (split, ("pool tap capacity 1",))}
            faults = [(2, "row 5"), (11, "blocked pad"), (15, "output isolation")]
        else:
            function = re.sub(r'truth = "011([01])"', lambda m: 'truth = "011'+str(1-int(m[1]))+'"', text)
            variants = {
                "no-xor": (edit(text, 'truth = "0110"', 'truth = "0111"'), ("blade", "resource")),
                "no-exit": (re.sub(r'^  \{name="surf".*\n', "", text, flags=re.M), ("no path",)),
                "polarity": (edit(text, "delay_ps=15,invert=true", "delay_ps=15"), ("net ",)),
            }
            faults = [(5, "row 6"), (6, "inverted spine open"), (15, "reserved bit")]
        versions = dict(base=text, rename=rename(text), reorder=reorder(text), function=function)
        packages = {v: package(kit, part, source, v) for v, source in versions.items()}
        bindings = {}
        for v in ("base", "function"):
            receipt = packages[v][1]
            bindings[v] = locked(kit, key+"lock-"+v, with_target(files, receipt)) if receipt else None

        for seed in SEEDS:
            root = key+str(seed)+"/"
            original = root+"base"

            def run(name, variant="base", *, design=files, board_data=board, supplied=None, **kwargs):
                inputs = {**design, "pins.json": json.dumps(board_data),
                          **(supplied if supplied is not None else {SOURCE: text})}
                return kit.run(root+name, implement, kit, inputs, part, seed, variant=variant, **kwargs)

            for v, declaration in versions.items():
                package_data, receipt = packages[v]
                run(v, variant=v, supplied={SOURCE: declaration}, receipt=receipt)
                if package_data:
                    run(v+"-packed", variant=v, supplied={PACK: package_data},
                        receipt=receipt, same_as=root+v)
                else:
                    kit.blocked(root+v+"-packed", key+"device/"+v+"/compile")
                if v != "base":
                    run(v+"-restore", same_as=original)
            alternate = dict(pins, blocked="X" if reed else "A3")
            run("repin", "pins", board_data=dict(board, pins=alternate))
            run("pins-restore", same_as=original)
            run("logic", "logic", design=altered)
            run("logic-restore", same_as=original)
            for label, (broken, expected) in variants.items():
                problem = run(label, supplied={SOURCE: broken}, reject=expected)
                if label == "polarity" and problem:
                    kit.run(root+"polarity-location", check_location, problem)
                if label == "overload":
                    run("split", "split", supplied={SOURCE: edit(split, "pools = {tap=1}", "pools = {tap=2}")},
                        retry=root+label, same_as=original)
                    run("shared-restore", same_as=original)
                else:
                    run(label+"-restore", retry=root+label, same_as=original)
            for label, wrong, reason in (
                ("missing-pin", dict(board, pins={k: v for k, v in pins.items() if k != "alarm"}), "alarm"),
                ("package", dict(board, package=board["package"][:-1]+"7"), "part/package mismatch"),
            ):
                run(label, board_data=wrong, reject=(reason,))
                run(label+"-restore", retry=root+label, same_as=original)

            if all(bindings.values()) and all(packages[v][0] for v in bindings):
                old, new = bindings["base"], bindings["function"]
                stale = {**new, "xumi.lock": old["xumi.lock"]}
                for kind in ("source", "packed"):
                    data_old = {SOURCE: text} if kind == "source" else {PACK: packages["base"][0]}
                    data_new = {SOURCE: function} if kind == "source" else {PACK: packages["function"][0]}
                    prefix = "lock-"+kind+"-"
                    run(prefix+"base", design=old, supplied=data_old, extra=["--locked"], same_as=original)
                    target = root+prefix+"binding"
                    run(prefix+"binding", design=old, supplied=data_new, extra=["--locked"], reject=("fabric_sha256",))
                    run(prefix+"stale", design=stale, supplied=data_new, extra=["--locked"],
                        reject=("E_LOCK",), retry=target)
                    run(prefix+"new", "function", design=new, supplied=data_new, extra=["--locked"],
                        retry=target, same_as=root+"function")
                    run(prefix+"restore", design=old, supplied=data_old, extra=["--locked"], same_as=original)
            else:
                kit.blocked(root+"lock-cycle", key+"lock or package")
            if original not in kit.images:
                kit.blocked(root+"faults", original)
                continue
            raw = kit.images[original]
            kit.run(root+"old-image", fault, raw, part, "function", "row 3" if reed else "row 6")
            for bit, expected in faults:
                copy = bytearray(raw)
                copy[bit//8] ^= 1 << (7-bit%8 if reed else bit%8)
                kit.run(root+"flip-"+str(bit), fault, copy, part, "base", expected)


def check_location(dest, reason):
    check("polarity at terminal 0" in reason or "wire 6 already driven" in reason, reason)
    return "scan/spine"
