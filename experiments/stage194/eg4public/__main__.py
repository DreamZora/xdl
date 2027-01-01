"""Compare a compiled PFB logic window against public EG4 positions and LUT models."""
import argparse
from collections import Counter
from copy import deepcopy
from itertools import combinations
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage194.targets.common import Audit, check

HERE = Path(__file__).resolve().parent
SOURCES = {
    "grid": "mmicko/prjtang/9c14c7bfc7cf155355cf5bbc2401c93a3a11a23a/eagle_s20.html",
    "parts": "mmicko/prjtang/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/devices.json",
    "model": "YosysHQ/yosys/890d930490ade901aa9cd5f9406ac8a476d7964f/techlibs/anlogic/cells_sim.v",
}
# (Number of inputs, beginning of logical INIT bank) from the registered plan.
MODES = {"M0": (5, 0), "M1": (5, 32), "M01": (6, 0),
         "L2": (6, 64), "L3": (6, 128), "L23": (7, 64)}
INIT6 = 0x0ffff00077778888
INIT7 = INIT6 | ((INIT6 ^ ((1 << 64) - 1)) << 64)


def upstream(audit, key):
    url = "https://raw.githubusercontent.com/" + SOURCES[key]
    audit.inputs.append(url)
    return subprocess.check_output([
        "curl", "-q", "-fsS", "--proto", "=https", "--max-time", "90", "--retry", "2", url,
    ], text=True)


def identify(parts, family, board):
    package = parts[family]["packages"][board["package"]]
    check("QFN88 identity", package, {"part": board["part"], "idcode": "0x06014c35"})
    return package


def oracle(audit):
    parts = json.loads(upstream(audit, "parts"))["families"]["eg4"]["devices"]
    for family in ("eagle_s20", "eagle_20"):
        device = parts[family]
        check(family + " geometry", (device["frames"], device["bits_per_frame"],
                                     device["db_bits_per_frame"]), (1259, 3904, 3892))
    board = json.loads((HERE.parent / "eg4/yadan_blink.pins.json").read_text())
    check("board target", (board["part"], board["package"]), ("EG4S20NG88", "QFN88"))
    other = {"part": "EG4A20NG88", "idcode": "0x0c014c35"}
    audit.reject("QFN88 identity", other, identify, parts, "eagle_20", board)
    package = identify(parts, "eagle_s20", board)

    html = upstream(audit, "grid")
    check("grid title", "<h1>EAGLE_S20 Tilegrid</h1>" in html, True)
    rows = re.findall(r"<tr>(.*?)</tr>", html, re.S)
    check("grid height", len(rows), 72)
    locations = {}
    counts = Counter()
    for y, row in enumerate(rows):
        cells = re.findall(r"<td [^>]*>(.*?)</td>", row, re.S)
        check(f"row {y} width", len(cells), 41)
        for x, cell in enumerate(cells):
            # Each cell has one base type but may also contain clock or hard resources.
            items = re.findall(r"<em>([^<]+)</em><br/><strong>([^<]+)</strong>", cell)
            base = [kind for name, kind in items if name == f"x{x}y{y}"]
            check(f"x{x}y{y} base", base in (["plb"], ["pib"]), True)
            locations[x, y] = sorted(kind for _, kind in items)
            counts.update(locations[x, y])
    check("base counts", (counts["plb"], counts["pib"]), (2450, 502))
    check("PFB count cross-check", (counts["plb"] * 8, counts["plb"] * 64), (19600, 156800))
    check("x15y18", locations[15, 18], ["gclk_spine_x15y18", "plb"])
    check("x16y18", locations[16, 18], ["dsp", "gclk_ctmux_ll", "gclk_spine_x16y18", "pib"])

    # Extract the concatenation order only; never execute fetched source.
    model = upstream(audit, "model")
    addresses = {}
    for n in (5, 6):
        body = model.split(f"module AL_MAP_LUT{n} (", 1)[1].split("endmodule", 1)[0]
        order, = re.findall(r"assign\s+o\s*=\s*INIT\s*>>\s*\{([^}]+)\};", body)
        pins = [name.strip().upper() for name in order.split(",")]
        check(f"AL_MAP_LUT{n} index", pins, list("ABCDEF"[:n][::-1]))
        addresses[n] = pins
    addresses[7] = ["G", *addresses[6]]
    return locations, addresses, {"QFN88": package, "plb": counts["plb"], "pib": counts["pib"],
                                  "x15y18": locations[15, 18], "x16y18": locations[16, 18]}


def check_rows(sites, wires, locations, addresses):
    values = {}
    for name, (n, base) in MODES.items():
        site = sites[name]
        xy = (site["x"], site["y"])
        check(name + " PLB", "plb" in locations[xy], True)
        check(name + " coordinate", xy, (15, 18))
        check(name + " role", (site["kind"], site["pad"], site["writes"]), ("lut", None, []))
        expected = {f"I{i}": f"{name}.{p}" for i, p in enumerate("ABCDEFG"[:n])}
        expected["O"] = f"{name}.O"
        check(name + " terminals", {k: wires[v] for k, v in site["pins"].items()}, expected)
        check(name + " rows", len(site["params"]), 1 << n)
        init = INIT7 if n == 7 else INIT6
        bank = 0 if n == 5 else base
        value = 0
        for row, (write,) in enumerate(site["params"]):
            inputs = {pin: row >> i & 1 for i, pin in enumerate("ABCDEFG")}
            index = int("".join(str(inputs[p]) for p in addresses[n]), 2)
            check(f"{name}[{row}] INIT", write >> 1, base + index)
            check(f"{name}[{row}] sense", write & 1, 1)
            # M0/M1 are the two halves of the M pair. L23 uses the
            # complement of the six-input witness when G selects L3.
            a, b, c, d, e, f, g = inputs.values()
            if n == 5:
                f = int(name == "M1")
            want = ((d & c) if f else (a & b)) ^ e ^ g
            got = (init >> ((write >> 1) - bank)) & 1
            check(f"{name}[{row}] output", got, want)
            value |= got << row
        values[name] = f"0x{value:0{(1 << n) // 4}x}"
    return values


def occupancy(sites, resources):
    claims = {name: [resources[i] for i in site["resources"]] for name, site in sites.items()}
    allowed = []
    for n in range(len(MODES) + 1):
        for subset in combinations(MODES, n):
            tokens = [r for name in subset for r in claims[name]]
            actual = len(tokens) == len(set(tokens))
            conflict = (("M01" in subset and bool({"M0", "M1"}.intersection(subset))) or
                        ("L23" in subset and bool({"L2", "L3"}.intersection(subset))))
            check("coexist " + "+".join(subset), actual, not conflict)
            if actual:
                allowed.append(subset)
    check("resource-compatible subsets", len(allowed), 25)
    for name in MODES:
        check(name + " slices", claims[name], [name[0] + "SLICE" + digit for digit in name[1:]])
    available = []
    blocked = set()
    for resource in (None, "MSLICE0", "MSLICE1", "LSLICE2", "LSLICE3"):
        if resource:
            blocked.add(resource)
        available.append([k for k in ("M01", "L2", "L3") if blocked.isdisjoint(claims[k])])
    check("remaining LUT6 choices", available, [["M01", "L2", "L3"], ["L2", "L3"],
                                               ["L2", "L3"], ["L3"], []])
    return {"claims": claims, "subsets": 64, "compatible": len(allowed), "available_lut6": available}


def compiled(xumi, work):
    source = HERE / "pfb"
    packed = work / "packed"
    for op in (["check", source], ["compile", source, "--out", packed], ["check", packed]):
        info = json.loads(subprocess.check_output([xumi, "device", *op]))
        check(str(op[0]), [info[k] for k in ("status", "schema", "sites", "wires", "switches", "bits")],
              ["ok", 2, 6, 41, 0, 192])
    query = json.loads(subprocess.check_output(
        [xumi, "device", "inspect", packed, "--bit", "32", "--bit", "128"]))
    owners = {m["bit"]: {v["site"]: v["parameter"] for v in m["owners"]} for m in query["matches"]}
    check("native owners", owners, {32: {"M1": 0, "M01": 32}, 128: {"L3": 0, "L23": 64}})

    board = HERE.parent / "eg4"
    out = work / "invalid"
    attempt = subprocess.run([xumi, "implement", board / "yadan_blink.xum",
                              "--timing", board / "yadan_blink.xumt",
                              "--pins", board / "yadan_blink.pins.json",
                              "--device-data", packed, "--out", out], capture_output=True, text=True)
    error = "E_DEVICE_DATA: target part/package mismatch"
    check("reject board delivery", (attempt.returncode, attempt.stdout, error in attempt.stderr,
                                    out.exists()), (1, "", True, False))
    package = json.loads((packed / "device.pir.json").read_bytes())
    check("source", package["source"] == (source / "device.toml").read_text(), True)
    return package, owners, attempt.stderr.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("--report", required=True, type=new_report)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="eg4-public-") as tmp:
        package, owners, blocked = compiled(args.xumi.resolve(), Path(tmp))
    audit = Audit()
    locations, addresses, reference = oracle(audit)
    device = package["device"]
    check("identity", (device["part"], device["package"]),
          ("eg4-pfb-x15y18-init-window", "internal-no-pads"))
    wires = package["bindings"]["wires"]
    resources = package["bindings"]["resources"]
    sites = {s["name"]: s for s in device["sites"]}
    check("modes", sorted(sites), sorted(MODES))
    for name, field, actual in (("M0", "M0 PLB", False), ("L2", "L2[30] INIT", 96),
                                ("L23", "L23[127] sense", 0)):
        wrong = {**sites, name: deepcopy(sites[name])}
        if name == "M0":
            wrong[name]["x"] = 16
        elif name == "L2":
            rows = wrong[name]["params"]
            rows[30], rows[32] = rows[32], rows[30]
        else:
            wrong[name]["params"][127][0] ^= 1
        audit.reject(field, actual, check_rows, wrong, wires, locations, addresses)
    reduced = {**sites, "M01": deepcopy(sites["M01"])}
    reduced["M01"]["resources"].remove(resources.index("MSLICE1"))
    audit.reject("coexist M1+M01", True, occupancy, reduced, resources)

    result = {
        "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "compiler": subprocess.check_output([args.xumi.resolve(), "--version"], text=True).strip(),
        "inputs": audit.inputs, "reference": reference, "sample": device["part"],
        "rejected": audit.rejections, "board_rejected": blocked, "init_owners": owners,
        "mode_rows": sum(len(s["params"]) for s in sites.values()),
        "truth": check_rows(sites, wires, locations, addresses),
        "occupancy": occupancy(sites, resources),
        "physical_addresses": "unknown", "routing": "not_run", "image_replay": "not_run",
        "native_port": "not_run", "board_test": "not_run",
    }
    save_report(args.report, json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
