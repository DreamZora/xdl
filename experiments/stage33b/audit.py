"""Cross-check model coverage, physical sites and raw configuration decoding."""

from collections import Counter
import json
import re


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def coverage(cells, model):
    counts = Counter(cell["type"] for cell in cells.values() if cell["type"] != "$scopeinfo")
    for name in counts:
        block = re.search(rf"^module {re.escape(name)}\b.*?^endmodule", model, re.M | re.S)
        require(block and re.search(r"\b(?:assign|always)\b", block.group()),
                f"missing behavior for {name}")
    return dict(counts)


def io_model(text):
    # Execute the two SB_IO combinational blocks also once at time zero.
    # Otherwise an already stable D_OUT_0=0 may leave dout at X until its first change.
    start = text.index("module SB_IO (")
    end = text.index("endmodule", start)
    body = text[start:end]
    require(body.count("always @* begin") == 2, "different SB_IO combinational blocks")
    return text[:start] + body.replace("always @* begin", "always_comb begin") + text[end:]


def declarations(text):
    # Icarus rejects ANSI outputs redeclared as regs. Do not rewrite any expressions.
    for pin in re.findall(r"^reg (pin_\d+) = 0;", text, re.M):
        text, n = re.subn(rf"\boutput {pin}\b", f"output reg {pin}", text)
        require(n == 1, f"unexpected output declaration {pin}")
        text = text.replace(f"reg {pin} = 0;", f"initial {pin} = 0;")
    return text


def drivers(text, error):
    # IceStorm's -D driver table omits some carry equations and tristate assigns.
    count = re.search(r"Single-driver-check failed for (\d+) nets:", error)
    reported = re.findall(r"^  (\w+) has 0 drivers: \[\]$", error, re.M)
    require(count and len(reported) == len(set(reported)) == int(count[1]),
            "unexpected single-driver diagnostics")
    for net in reported:
        assignments = re.findall(rf"^assign {net} = (.*);$", text, re.M)
        require(len(assignments) == 1, f"missing or multiple drivers for {net}")
        if net == "pin_87":
            require(re.fullmatch(r"n\d+ \? n\d+ : 1'bz", assignments[0]), "lost tri-state driver")
        else:
            require(assignments[0].startswith("/* CARRY "), f"unexpected driver for {net}")
    return reported


def sites(cells, text):
    def decoded(tag, suffix=""):
        matches = re.findall(r"/\* " + tag + r"\s+(\d+)\s+(\d+)\s+(\d+) \*/" + suffix, text)
        return {f"X{x}/Y{y}/lc{i}" for x, y, i in matches}

    lcs = {c["attributes"]["NEXTPNR_BEL"]: c["parameters"]
           for c in cells.values() if c["type"] == "ICESTORM_LC"}
    result = {}
    for kind, tag, suffix in (("CARRY_ENABLE", "CARRY", ""), ("DFF_ENABLE", "FF", " always")):
        enabled = {bel for bel, params in lcs.items() if params[kind] == "1"}
        require(enabled and enabled == decoded(tag, suffix), f"wrong {tag} sites in readback")
        result[tag] = len(enabled)
    luts = decoded("LUT")
    extra = luts - lcs.keys()
    require(lcs.keys() <= luts and extra <= decoded("LUT", r" (?:n\d+|pin_\d+);"),
            "missing LUT or unexplained logic outside placed LCs")
    return dict(result, LUT=len(luts), passthrough=sorted(extra))


def review(work, model, text, log):
    mapped = json.loads((work/"mapped.json").read_text())["modules"]["Pins"]
    routed = json.loads((work/"routed.json").read_text())["modules"]["top"]
    cells = routed["cells"]
    before, after = coverage(mapped["cells"], model), coverage(cells, model)
    require(set(before) == {"SB_LUT4", "SB_CARRY", "SB_IO", "SB_DFFR", "SB_DFFS",
                            "SB_DFFER", "SB_DFFES", "SB_DFFE"}, "unexpected mapped primitives")
    require(set(after) == {"ICESTORM_LC", "SB_GB", "SB_IO"} and after["SB_IO"] == 23,
            "unexpected routed primitives")
    settings = routed["settings"]
    require((settings["arch.type"], settings["arch.package"], settings["placer"], settings["router"],
             int(settings["route"], 2), float(settings["target_freq"])) ==
            ("hx1k", "tq144", "heap", "router1", 1, 25e6), "wrong target")
    hops = sum(n["attributes"].get("ROUTING", "").count("->") for n in routed["netnames"].values())
    require(hops > 0, "route missing")
    constrained = dict(re.findall(r"constrained '([^']+)' to bel '([^']+)'", log))
    actual = {("gpio" if k == "pad" else k.removesuffix("$sb_io")): c["attributes"]["NEXTPNR_BEL"]
              for k, c in cells.items() if c["type"] == "SB_IO"}
    pcf = dict(re.findall(r"^set_io (\S+) (\d+)$", (work/"board.pcf").read_text(), re.M))
    numbers = re.findall(r"(?:input|output|inout) pin_(\d+)", text)
    require(actual == constrained and actual.keys() == pcf.keys() and
            len(set(actual.values())) == len(set(numbers)) == 23 and
            sorted(numbers) == sorted(pcf.values()), "pinout mismatch")
    require(cells["pad"]["parameters"] == {"PIN_TYPE": "101001", "PULLUP": "0"}
            and "inout pin_87" in text, "unexpected pad behavior")
    fmax = json.loads((work/"timing.json").read_text())["fmax"]
    require(set(fmax) == {f"{d}_clk$SB_IO_IN_$glb_clk" for d in ("sys", "io")} and
            all(t["achieved"] >= t["constraint"] == 25 for t in fmax.values()), "timing failed")
    return dict(mapped=before, routed=after, readback=sites(cells, text), hops=hops, fmax_MHz=fmax)
