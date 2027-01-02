"""Train from explicit controls; never use the residual positions to select a field."""
import json
from pathlib import Path
import re
import sys
import tomllib

from audit import command_values
from frames import check, parse
from pins import at, changes
from projection import frames
from readback import payload, reject

PERSIST = ("done", "init", "both")
ROUTES = (
    "x14y0.inck_2,x14y0.gclkiob_5",
    "x14y0.gclkiob_5,x19y0.gckiob_1",
    "x19y0.gckiob_1,x19y0.gckio1",
    "x19y0.gckio1,x19y0.vpmx1b",
    "x19y0.vpmx1b,x16y36.vtk25",
)


def body(path):
    text = path.read_text()
    return text[text.index("Pnl Version:"):]


def changed(text, old, new):
    check(text.count(old) == 1, "ambiguous source")
    return text.replace(old, new)


def remove(text, kind, name):
    begin = text.index("\n\t"+kind+" "+name+"\n")
    end = text.index("\n\t}\n", begin)+3
    return text[:begin]+text[end:]


def check_inputs(text, pins):
    for number in pins:
        marker = "LOCATION:P"+number+"\n"
        start = text.rindex("\n\tinstance ", 0, text.index(marker))
        block = text[start:text.index("\n\t}\n", start)]
        check(all(key in block for key in ("model iol;", "MODE:IN\n", "PULLMODE:PULLUP\n",
                                          "IOTYPE:LVCMOS33\n", "HYSTERESIS:OFF\n", "PCICLAMP:OFF\n",
                                          "TSMUX:1\n")), "unexpected input pad")


def layouts(label):
    text = body(Path("/"+label+".pnl"))
    adc = Path("/"+label+".adc").read_text()
    yield "base", text, adc
    for option in PERSIST:
        modified = text
        for property_name in ("done", "init"):
            if option in (property_name, "both"):
                key = property_name.upper()+"_PERSISTN:"
                modified = changed(modified, key+"ENABLE", key+"DISABLE")
        yield option, modified, adc
    if label in ("hand", "serial"):
        check_inputs(text, ("34", "50"))
        for port in ("clk", "key_n"):
            net = port+"_dup_1"
            start = text.index("\n\tnet "+net+"\n")
            detached = remove(text, "net", net)
            yield port+"_without_net", detached, adc
            terminal, = [line for line in text.splitlines(keepends=True) if line.startswith("\t\tinput "+port+" ")]
            rule, = [line for line in adc.splitlines(keepends=True) if "{"+port+"}" in line]
            inst, = re.findall(r"^\s*(\S+), di, \[\d+,\d+\] ;$", text[start:text.index("\n\t}\n", start)], re.M)
            absent = remove(detached, "instance", inst)
            yield port+"_absent", changed(absent, terminal, ""), changed(adc, rule, "")
        for i, edge in enumerate(ROUTES):
            yield "edge"+str(i), changed(text, "\t\t\t"+edge+";\n", ""), adc
    yield "restore", text, adc


def prepare():
    counts = {}
    for label in ("simple", "hand", "serial"):
        total = 0
        for name, pnl, adc in layouts(label):
            for ext, data in ((".pnl", pnl), (".adc", adc)):
                with Path("/data", label+"_"+name+ext).open("x") as stream:
                    stream.write(data)
            total += 1
        counts[label] = total
    return counts


def decode(label, path):
    raw = path.read_bytes()
    if label in ("simple", "local"):
        data = payload(raw)
    else:
        data = parse(raw, "hand_blink" if label == "hand" else "yadan_monitor")
    registers, matches, _ = command_values(raw)
    check(matches, "user code")
    return data, registers


def measure(label, log):
    original, registers = decode(label, Path("/"+label+".bit"))
    samples = {}
    for name, text, _ in layouts(label):
        directory = Path("/controls", label, label+"_"+name)
        sample = json.loads((directory/"sample.json").read_bytes())
        step, = sample["steps"]
        row = log[name] = dict(exit=step["exit_code"])
        messages = (directory/"td.log").read_text(errors="replace")
        if step["exit_code"] or re.search(r"\b(error|warning):", messages, re.I):
            row["status"] = "tool_diagnostic"
            continue
        check('start command "read_pnl ./original.pnl"' in messages and
              'start command "read_adc ./original.adc"' in messages and
              'start command "bitgen -bit ./design.bit"' in messages, "missing input or output")
        received = body(directory/"td/check.pnl")
        # Record all normalizations, even the sequential physical IDs of surviving nets.
        row["exact_body"] = text == received
        if not row["exact_body"]:
            check(name.endswith(("_absent", "_without_net")), "unexpected PNL normalization")
            identifiers = iter(range(text.count("phyID=")))
            text = re.sub(r"phyID=\d+", lambda match:"phyID="+str(next(identifiers)), text)
        if text != received:
            row["status"] = "pnl_difference"
            continue
        data, commands = decode(label, directory/"td/design.bit")
        row["changed_commands"] = [k for k in registers if commands[k] != registers[k]]
        check(set(row["changed_commands"]) <= {"C1"}, "unexpected control command")
        row["payload_delta"] = len(changes(original, data))
        row["status"] = "read_back"
        samples[name] = data
    for name in ("base", "restore"):
        if name in samples:
            check(samples[name] == original and not log[name]["changed_commands"], "unmodified design")
    return samples


def settings(images, label):
    base = images["base"]

    def difference(first, second, count):
        positions = changes(images[first], images[second])
        check(len(positions) == count and all(at(images[first], p) and at(base, p) for p in positions),
              "unexpected positions: "+label+" "+second)
        return [[bit, True] for bit in sorted(positions)]

    config = difference("base", "done", 1)+difference("base", "init", 1)
    check(sorted(config) == difference("base", "both", 2), "persistence interaction")
    if label == "simple":
        return config
    sites = {k:difference(k+"_without_net", k+"_absent", 2) for k in ("clk", "key_n")}
    for name in ("edge0", "edge2", "edge4"):
        difference("base", name, 0)
    switches = dict(global_in=difference("base", "edge1", 1), global_mux=difference("base", "edge3", 3))
    points = {bit for entries in [config, *sites.values(), *switches.values()] for bit,_ in entries}
    check(len(points) == 10, "overlapping properties")
    for name, data in images.items():
        actual = changes(data, base) & points
        if name.startswith(("clk_", "key_n_")):
            pin = "clk" if name.startswith("clk_") else "key_n"
            expected = [] if pin == "key_n" else switches["global_in"]+switches["global_mux"]
            if name.endswith("_absent"):
                expected = expected + sites[pin]
            check(actual == {bit for bit,_ in expected}, "unexpected net removal")
    return dict(sites=sites, switches=switches, config=config)


def check_levels(actual, active, observed):
    check({bit for bit in observed if at(actual, bit)} == active, "unmatched field")


def train():
    report = {}
    signals = {}
    for label in ("simple", "hand", "serial"):
        report[label] = {}
        data = measure(label, report[label])
        check(len(data) == (5 if label == "simple" else 14), label+" missing sample")
        signals[label] = settings(data, label)
    fields = signals["hand"]
    check(fields == signals["serial"] and fields["config"] == signals["simple"], "cross-design mismatch")
    with Path("/data/fields.json").open("x") as out:
        print(json.dumps(fields), file=out)
    return report


def audit():
    fields = json.loads(Path("/fields.json").read_bytes())
    rows = json.loads(Path("/cross.json").read_bytes())
    observed = {r["pos"] for r in rows.values() if len(r["transitions"]) == 234 and all(r["transitions"])}
    model = tomllib.loads(Path("/input.toml").read_text())
    assigned = {w["bit"] for owner in model["sites"] + model["switches"] for w in owner.get("writes", [])}
    assigned.update(model["modes"]["ten"]["nodes"][0]["offsets"])
    entries = [fields["config"], *fields["sites"].values(), *fields["switches"].values()]
    derived = {bit for entries_by_owner in entries for bit, value in entries_by_owner if value}
    check(len(derived) == 10 and derived == observed, "census mismatch")
    check(len(assigned) == 4205 and not assigned & derived, "already assigned")
    report = dict(assigned=len(assigned), attributed=len(derived), board="not_run", timing="not_verified",
                  controls={}, cases={}, rejected=[])
    config = {bit for bit,_ in fields["config"]}
    pins = {bit for bit,_ in fields["sites"]["clk"]}
    clock = {bit for values in fields["switches"].values() for bit,_ in values}
    for design, expected in (("simple", config), ("local", config|pins), ("hand", derived), ("serial", derived)):
        text = body(Path("/"+design+".pnl"))
        check(all(("LOCATION:P"+number+"\n" in text) == enabled for number, enabled in
                  (("34", design != "simple"), ("50", design in ("hand", "serial")))), "wrong reference pins")
        if design == "local":
            check_inputs(text, ("34",))
        check(all((edge in text) == (design in ("hand", "serial")) for edge in ROUTES), "wrong clock route")
        data, _ = decode(design, Path("/"+design+".bit"))
        check_levels(data, expected, derived)
        report["controls"][design] = len(expected)
        if design == "local":
            fault = reject("unmatched field", check_levels, data, config | pins | clock, derived)
            report["rejected"].append("global path on local: "+fault)
    for name in json.loads(Path("/cases.json").read_bytes()):
        original = frames(Path("/native", name).read_bytes())
        vendor = parse(Path("/"+name+"/design.bit").read_bytes(), "yadan_blink")
        text = body(Path("/"+name+"/check.pnl"))
        check(all(text.count(key+"_PERSISTN:ENABLE\n") == 1 for key in ("DONE", "INIT")), "persistence")
        check(all(text.count(edge+";") == 1 for edge in ROUTES), "common trunk")
        check(all(text.count("LOCATION:P"+num+"\n") == 1 for num in ("34", "50")), "input pads")
        check_inputs(text, ("34", "50"))
        check_levels(vendor, derived, derived)
        check_levels(original, set(), derived)
        gap = changes(original, vendor)
        check(len(gap) == 49 and derived < gap and all(at(vendor, bit) for bit in gap), "residual")
        report["cases"][name] = dict(previous=len(gap), explained=len(derived), outside=len(gap-derived))
    for owner, entries_by_owner in zip(("config", *fields["sites"], *fields["switches"]), entries, strict=True):
        subset = {bit for bit, _ in entries_by_owner}
        report["rejected"].append(owner+": "+reject("unmatched field", check_levels, vendor, derived-subset, derived))
    check_levels(vendor, derived, derived)
    return report


if __name__ == "__main__":
    print(json.dumps({"prepare":prepare, "train":train, "audit":audit}[sys.argv[1]](), indent=2))
