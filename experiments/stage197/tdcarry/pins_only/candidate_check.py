"""Read actual divider deliveries and the existing independent TD control offline."""
from copy import deepcopy
import json
from pathlib import Path
import re
import sys
import traceback

import check as reference
import comparison
import connected
import feedback
from frames import check, parse, FRAMES, Difference
import logic
from predict import predictor
from prepare import PINS
from projection import frames
import whole

# (selected edges, known locations, explicit writes, TD ones still missing)
PACKAGES = {"three": (198, 2927, 2919, 398), "connected": (290, 3997, 3989, 139)}
REPAIRS = ["conditional", "one_copy", "comparison", "word_clear", "original"]
BRANCHES = {"split": (304, 4400, 4392, 5), "complete": (304, 4405, 4397, 0)}


def failure(text):
    """Keep the order of reported candidates. A truncated search isn't a proof."""
    prefix = "E_IMPLEMENT: no verified implementation: "
    if not text.startswith(prefix):
        return []
    # A semicolon also separates reasons *inside* one failed candidate.
    entries = re.split(r"; (?=[a-z0-9-]+: (?:joint search|no feasible placement))", text[len(prefix):])
    records = []
    for entry in entries:
        name, _, detail = entry.partition(": ")
        if not re.fullmatch("[a-z0-9-]+", name):
            continue
        notes = []
        for item in detail.split("; "):
            if "contend for wire" in item:
                kind = "wire_conflict"
            elif "resource " in item and "occupied" in item:
                kind = "occupied"
            elif "no path" in item:
                kind = "unreachable"
            elif "no compatible" in item or "no available" in item:
                kind = "no_compatible_site"
            elif "conflicting configuration" in item:
                kind = "configuration"
            else:
                kind = "other"
            if kind not in notes:
                notes.append(kind)
        records.append(dict(mapping=name, search_limited="budget exhausted" in detail, reasons=notes))
    return records


def identify(pairs, implicit):
    # Verify the replicated state at the real output before matching physical endpoints.
    # The replica samples the *old* lit, not an extra stage after lit.
    cells = [cell for cell, _ in pairs.values()]
    named = {cell["name"]:cell for cell in cells}
    sources = {net:cell for cell in cells for net in cell["outputs"].values()}
    pad = pairs["P23"][0]
    check(pad["name"] == ("lit$output_shadow" if implicit else "pad"), "pad origin")
    lamp = named["lit"]
    check(pad["kind"] == "adff_high_0_ce_high" and lamp["kind"] == "adff_high_0", "state modes")
    check(named["led"]["inputs"] == {"I":pad["outputs"]["Q"]}, "actual output")
    for role, net in (("CLK", named["clk"]["outputs"]["O"]),
                      ("ARST", named["xumi$sys$release[1]"]["outputs"]["Q"])):
        check(pad["inputs"].get(role) == lamp["inputs"].get(role) == net, "different "+role)
    toggle = sources[lamp["inputs"]["D"]]
    invert = sources[pad["inputs"]["D"]]
    check(invert["kind"] == "truth:10" and invert["inputs"] == {"I0":lamp["outputs"]["Q"]}, "inversion")
    if implicit:
        check(invert["name"] == "lit$output_inv", "inverter origin")
    enable = pad["inputs"].get("EN")
    check(enable is not None and toggle["kind"] == "truth:0110" and
          sorted(toggle["inputs"].values()) == sorted((lamp["outputs"]["Q"], enable)), "pad enable")


def split_entry(pairs):
    cells = {c["name"]:c for c,_ in pairs.values()}
    bit = cells["count[0]"]
    gate = pairs["helper"][0]
    check(gate["kind"] == "truth:10" and gate["inputs"] == {"I0":bit["outputs"]["Q"]}
          and bit["inputs"]["D"] == gate["outputs"]["O"], "low inverter")
    carry = bit["outputs"]["Q"]
    offset = 1
    for n, width in enumerate((2, 4, 4, 4, 4, 4)):
        stage = pairs[f"segment{n}"][0]
        exit_role = "out" if n < 5 else "sum"
        check(stage["kind"] == f"adder:{width}:a:in:{exit_role}", "branch segment")
        check(stage["inputs"]["CI"] == carry, "carry source")
        for i in range(width):
            check(stage["inputs"][f"A{i}"] == cells[f"count[{offset+i}]"]["outputs"]["Q"], "segment input")
        carry = stage["outputs"].get("QCO")
        offset += width
    check(offset == 23 and carry is None, "branch width")


def signature(folder, pairs, report, implicit, split):
    if split:
        pads = {cell["name"]:site["pad"] for cell, site in pairs.values()
                if cell["kind"] in {"input", "clock", "output"}}
        check(pads == PINS == report["pins"] and len(pairs) == 57, "split pins or cell count")
        check(sum(c["kind"].startswith("adff_") for c,_ in pairs.values()) == 27, "split register count")
        split_entry(pairs)
    else:
        comparison.ports(pairs, report)
    identify(pairs, implicit)
    check(("-output-shadow" in report["mapping"]) == implicit, "shadow mapping")
    if implicit:
        pairs = deepcopy(pairs)
        pairs["P23"][0]["name"] = "pad"
    return comparison.signature(folder, pairs, report)


def faults(pairs, raw, settings, mask, split):
    rejected = {}
    if split:
        wrong = deepcopy(pairs)
        wrong["segment0"][0]["inputs"]["CI"] = wrong["helper"][0]["outputs"]["O"]
        rejected["inverted_ci"] = whole.reject("carry source", split_entry, wrong)
    for name, reason in (("origin", "pad origin"), ("lost_ce", "pad enable"), ("clock", "different CLK")):
        wrong = deepcopy(pairs)
        pad = wrong["P23"][0]
        if name == "origin":
            pad["name"] = "count[0]$output_shadow"
        elif name == "lost_ce":
            del pad["inputs"]["EN"]
        else:
            pad["inputs"]["CLK"] = pad["inputs"]["ARST"]
        rejected[name] = whole.reject(reason, identify, wrong, name == "origin")
    wanted = whole.bitmap(p for p,v in settings.items() if v)
    wrong = whole.projection(whole.flip(raw, min(settings)))
    rejected["crc_valid_bit"] = whole.reject("wrong field value", whole.check_image, wrong, wanted, mask)
    identify(pairs, False)
    whole.check_image(whole.projection(raw), wanted, mask)
    return rejected


def calibration():
    design = Path("/reference.pnl").read_text()
    check(design[design.index("Pnl Version:"):] == Path("/requested.pnl").read_text(), "reference placement")
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    fields = json.loads(Path("/fields.json").read_bytes())
    hand, _, _ = feedback.read("hand", locate, fields)
    expected = [c.tables for c in feedback.chain(hand)]

    def verify(raw):
        circuit, _ = feedback.project(design, frames(raw), locate, fields)
        for lamp in (0, 1):
            check(not feedback.replay(circuit, "count", "xumi$sys$release", expected, lamp), "lamp transition")
    return verify


def full_records(graph, pairs, edges, settings, raw, native, scope):
    alternatives, reset = connected.pad_reset(graph)
    check(edges & alternatives == {"p23_rst_0_0"} and settings[reset], "pad reset path")
    extension, bits = connected.complete_enables(connected.read(Path("/"), "enable"))
    selected = pairs.keys() & extension.keys()
    check(len(selected) == 8 and {extension[k][0][0] for k in selected} == bits, "enable selection")
    for name in selected:
        (bit, value), = extension[name]
        check(dict(bit=bit, value=bool(value)) in pairs[name][1]["writes"] and settings[bit], "enable field")
    check(len(raw) == 624470 and raw == connected.frame_records(Path("/reference.bit").read_bytes()),
          "TD main records")
    check(native.bit_count() == 1180 and not (native & whole.bitmap(scope - settings.keys())), "ones")
    return dict(matched_record_bytes=len(raw), ones=native.bit_count(),
                unmodeled_zeroes=whole.PAYLOAD_BITS - len(scope),
                corruptions=connected.corruptions(raw, native, scope, bits))


def prior(package, graph, vendor):
    root = Path("/"+package+"/prior")
    pairs, raw, report = logic.read(root)
    settings, edges, identity = connected.actual(root, graph, 3)
    sites = whole.positions(graph["sites"] + graph["switches"])
    scope = sites | set(graph["modes"]["ten"]["nodes"][0]["offsets"])
    split = package in BRANCHES
    if split:
        scope.update(w["bit"] for group in graph["groups"] for w in group["members"])
    mask = whole.bitmap(scope)
    native = whole.projection(raw)
    whole.check_image(native, whole.bitmap(p for p,v in settings.items() if v), mask)
    check(not (vendor ^ native) & mask and not native & ~vendor, "reference window")
    missing = (vendor & ~native).bit_count()
    counts = (BRANCHES if split else PACKAGES)[package]
    check((len(edges), len(scope), len(settings), missing) == counts, "reference counts")
    board = connected.read(Path("/"+package), "pins")
    check(board["pins"] == PINS and sorted(board["disabled_switches"]) == sorted(report["disabled_switches"]),
          "original board")
    summary = dict(switches=len(edges), absolute=len(scope), written=len(settings), inactive=len(scope)-len(settings),
                   missing=missing, extra=0, faults=faults(pairs, raw, settings, mask, split))
    if package == "complete":
        summary.update(full_records(graph, pairs, edges, settings, raw, native, scope))
    baseline = signature(root, pairs, report, False, split)
    return summary, (baseline, report, raw, (settings, edges, identity))


def attempt(dest, label, code, name, source, graph, control, replay):
    baseline, old, raw, selection = control
    check((dest/name).read_text() == source, "input changed")
    text = (dest/"implement.log").read_text()
    output = (dest/"stdout").read_text()
    expected = {name, "stdout", "implement.log"}
    files = {f.name for f in dest.iterdir()}
    rejected = code == 1 and text.startswith("E_IMPLEMENT:") and not output
    if label == "wrong_port":
        check(rejected and "led_other: missing pad" in text, "wrong port accepted or misdiagnosed")
        check(files == expected, "residual products")
        return dict(status="rejected", code=code, reason="missing pad", clean=True)
    if code:
        return dict(status="E_IMPLEMENT" if rejected else "execution_error", code=code,
                    clean=files == expected, candidates=failure(text))
    root = dest/"delivery"
    check(files == expected | {"delivery"} and {f.name for f in root.iterdir()} ==
          {"report.json", "layout.json", "circuit.json", "image.bit"}, "delivery inventory")
    pairs, current, report = logic.read(root)
    check(report == json.loads(output), "delivery receipt")
    check(report["status"] == "ok" and report["seed"] == 1 and report["top"] == Path(name).stem, "top")
    for key in ("disabled_switches", "part", "package", "revision", "device_bindings", "image_bytes"):
        check(report[key] == old[key], "changed "+key)
    constraints = report["constraints"]
    original = name == "yadan_blink.xum"
    params = {"CLK_HZ":24_000_000,"BLINK_HZ":2} if original else {"INIT":0,"KEY":3}
    check(constraints["parameters"] == params, "parameters")
    for key in ("clocks","unconstrained_clocks","unconstrained_io","clock_bindings","sta"):
        check(constraints[key] == old["constraints"][key], "timing scope")
    implicit = label == "one_copy" or original
    comparison.same(baseline, signature(root, pairs, report, implicit, dest.parent.name in BRANCHES))
    check(connected.actual(root, graph, 3) == selection, "selected paths or writes")
    check(current == raw, "actual frame differences")
    if dest.parent.name == "complete":
        check(current == connected.frame_records(Path("/reference.bit").read_bytes()), "TD record mismatch")
    replay(current)
    return dict(status="verified", mapping=report["mapping"], shadow=implicit, cells=len(pairs),
                registers=27, states=2*feedback.STATES, wrong=0, changed=0)


def main():
    data = json.loads(Path("/candidate/production.json").read_bytes())
    snippets = json.loads(Path("/snippets.json").read_bytes())
    identity = data["identity"]
    branch = sys.argv[1]
    split = branch in BRANCHES
    repairs = ["original"] if split else REPAIRS
    cases = [*repairs, "wrong_port", "restored"]
    check([row[0] for row in snippets] == cases, "cases")
    for label, name, text in snippets:
        if label != "wrong_port":
            check(Path("/old", label, name).read_text() == text, "different historical source")
    check(Path("/old/revision.txt").read_text().strip() == whole.REVISION, "historical sources")
    if split:
        old = connected.read(Path("/branch"), "report")
        check(old == connected.read(Path("/"), "baseline"), "split evidence")
        check(Path("/branch/revision.txt").read_text().strip() == identity["baseline"] == old["revision"],
              "split revision")
    else:
        check(Path("/three/revision.txt").read_text().strip() == whole.REVISION == identity["baseline"]
              == connected.read(Path("/connected"), "report")["revision"], "original revision")
    result = dict(**data["identity"], python=sys.version.split()[0], frames=FRAMES, pins=PINS,
                  timing="not_verified", board="not_run", packages={}, passed=True)
    replay = calibration()
    vendor = int.from_bytes(b"".join(parse(Path("/reference.bit").read_bytes(), "yadan_blink")), "big")
    check(data["attempts"].keys() == ({branch} if split else PACKAGES.keys()), "packages")
    if branch == "complete":
        check(snippets[0][1:] == snippets[-1][1:] and snippets[0][1] == "yadan_blink.xum",
              "restore original lamp")
    for package, codes in data["attempts"].items():
        check(list(codes) == cases, "trial order")
        graph = connected.load("/"+package+"/device.toml")
        summary, control = prior(package, graph, vendor)
        result["packages"][package] = summary
        outcomes = summary["cases"] = {}
        for label, name, text in snippets:
            try:
                dest = Path("/candidate", package, label)
                outcomes[label] = attempt(dest, label, codes[label], name, text, graph, control, replay)
                if package == "complete" and outcomes[label]["status"] == "verified":
                    if label == "restored":
                        check(outcomes["original"]["status"] == "verified", "unverified first delivery")
                        for file in ("image.bit", "circuit.json", "layout.json"):
                            original = dest.parent/"original/delivery"/file
                            check(original.read_bytes() == (dest/"delivery"/file).read_bytes(), "changed "+file)
                    outcomes[label]["matched_record_bytes"] = summary["matched_record_bytes"]
            except (Difference, KeyError, IndexError, ValueError, OSError, TypeError) as error:
                print(package, label, file=sys.stderr)
                traceback.print_exc()
                outcomes[label] = dict(status="mismatch", first=str(error) if isinstance(error, Difference)
                                       else type(error).__name__)
        summary["verified"] = sum(outcomes[k]["status"] == "verified" for k in repairs)
        summary["restored"] = outcomes["restored"]["status"] == "verified"
        result["passed"] &= (summary["verified"] == len(repairs) and summary["restored"]
                             and outcomes["wrong_port"]["status"] == "rejected")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
