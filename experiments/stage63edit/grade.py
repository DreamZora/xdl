"""Read untouched submissions and check both clock scenarios against independent pin pairs."""
from difflib import SequenceMatcher
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tomllib

from experiments.stage61.__main__ import CORNERS, PKG, require
from experiments.stage61inventory.test_inventory import oracle
from . import HERE, LEAF, SCENARIOS, SOURCE, TIMING, TOP, packet


def signature(obj):
    return sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def receive(key, source, attempt="first"):
    dest = HERE/"answers"/key/attempt
    dest.mkdir(parents=True)
    allowed = {"start", "end", *SOURCE}
    extra = {p.name for p in source.iterdir()} - allowed - {"TASK.txt"}
    if (source/"TASK.txt").read_text() != packet(key)["TASK.txt"]:
        extra.add("TASK.txt")
    for name in allowed:
        p = source/name
        if p.is_symlink() or not p.is_file():
            extra.add(name)
        else:
            (dest/name).write_bytes(p.read_bytes())
    (dest/"extra.json").write_text(json.dumps(sorted(extra))+"\n")
    return dest


def submission(key, path, budget=300):
    original = packet(key)
    edits = {}
    for name in SOURCE:
        before, after = original[name].splitlines(), (path/name).read_text().splitlines()
        changes = [row for row in SequenceMatcher(None, before, after).get_opcodes() if row[0] != "equal"]
        if changes:
            edits[name] = dict(added=sum(e-d for _, _, _, d, e in changes),
                               deleted=sum(c-b for _, b, c, _, _ in changes))
    elapsed = int((path/"end").read_text()) - int((path/"start").read_text())
    return dict(elapsed_ns=elapsed, within_budget=0 <= elapsed <= budget*10**9,
                edits=edits, extra=json.loads((path/"extra.json").read_text()),
                packet=signature(original), submitted=signature({f: (path/f).read_text() for f in SOURCE}))


def public(path, compiler):
    cmd = [compiler.resolve(), TOP, "--lib", LEAF, "--timing", TIMING, "--emit", "timing"]
    result = subprocess.run(cmd, cwd=path, capture_output=True, text=True, timeout=30)
    if result.returncode:
        return dict(exit=result.returncode, diagnostic=result.stderr.strip()[:800])
    for name in SCENARIOS:
        try:
            tomllib.loads((path/name).read_text())
        except tomllib.TOMLDecodeError as error:
            return dict(exit=1, diagnostic=f"{name}: {error}")
    return dict(exit=0, diagnostic="")


def expected(key, original):
    # Picoseconds. The initial contracts were identical in both directions.
    if original:
        return {"tx_rst": ("tx_clk", 100, 200), "rx_rst": ("rx_clk", 100, 200)}
    if key.startswith("a-"):
        return {"tx_rst": ("tx_clk", 125, 375), "rx_rst": ("rx_clk", 150, 450)}
    return {"tx_rst": ("tx_clk", 100, 200), "sink_clear": ("rx_clk", 175, 525)}


def scope(key, path, original):
    src = packet(key)
    answer = {name: (path/name).read_text() for name in SOURCE}
    top = src[TOP]
    if not original and key.startswith("b-"):
        top = top.replace("in rx_rst:", "in sink_clear:").replace("high(rx_rst)", "high(sink_clear)")
        top = top.replace("rx_rst = rx_rst", "rx_rst = sink_clear")
    require(answer[TOP] == top and answer[LEAF] == src[LEAF], "changed hardware")
    # Preserve every line except those carrying a value or port being changed.
    editable = set()
    if not original:
        editable = {"tx_rst", "rx_rst"} if key[0] == "a" else {"rx_rst"}
    for name in (*SCENARIOS, TIMING):
        before, after = src[name].splitlines(), answer[name].splitlines()
        require(len(after) == len(before), name)
        for i, line in enumerate(before):
            if name == TIMING and any(line.startswith(f"    reset {port} ") for port in editable):
                continue
            if name in SCENARIOS and any(before[i-offset] == f"[resets.{port}]"
                                         for port in editable for offset in (0, 2, 3) if i >= offset):
                continue
            require(line == after[i], f"unrelated edit to {name}:{i+1}")
    wanted = expected(key, original)
    for file in SCENARIOS:
        rows = tomllib.loads(answer[file]).get("resets", {})
        if key.endswith("timing"):
            require(not rows, "repeated reset budget")
        else:
            require(rows.keys() == wanted.keys(), "wrong budget ports")
            for name, (clock, lo, hi) in wanted.items():
                row = rows[name]
                require(row["clock"] == clock and Fraction(row["min_ns"])*1000 == lo
                        and Fraction(row["max_ns"])*1000 == hi, "wrong scenario delay")
    return wanted


def review(record, wanted, reviewed):
    require(record["status"] == "met" and not record["unresolved"], "timing not met")
    ports = {p: row for p, row in record["ports"].items() if row["reset"]}
    require(ports.keys() == wanted.keys(), "wrong physical controls")
    for name, (clock, lo, hi) in wanted.items():
        row = ports[name]
        require(row["clock"] == clock and row["direction"] == "input"
                and Fraction(row["min"])*1000 == lo and Fraction(row["max"])*1000 == hi,
                "wrong physical delay")
    resources = record["resources"]

    def logical(pin):
        if "/" not in pin:
            return pin
        alias, = resources["aliases"][pin.partition("/")[0]]
        return alias["signal"].removeprefix("EventMeter.")

    pairs = {(a if a != "rx_rst" or a in wanted else "sink_clear", b) for a, b in oracle(True)}
    resets = {(name, logical(cell+"/D")) for cell, name in resources["sync_controls"].items()}
    require(len(resets) == 12 and resets == {(a, b) for a, b in pairs if a in wanted}, "wrong reset fanout")
    cuts = {("link.req[0]", "link.xumi$arrived$meta[0]"),
            ("link.ack[0]", "link.xumi$confirmed$meta[0]")} if reviewed else set()
    required = {(a, b, m) for a, b in pairs for m in ("min", "max")}
    require(record["views"].keys() == set(CORNERS), "corner coverage")
    views = {}
    for corner, view in record["views"].items():
        found = set()
        for row in view["points"]:
            a, b = logical(row["start"]), logical(row["end"])
            found.add((a, b, row["mode"]))
            require(row["status"] == ("waived" if (a, b) in cuts else "MET"), "incorrect waiver")
            if a in wanted:
                require(row["launch"] == row["capture"] == wanted[a][0], "wrong reset capture clock")
        require(found == required and len(view["points"]) == 124, "incomplete pairs")
        views[corner] = signature(view["points"])
    return dict(views=views, observed=124-2*len(cuts), waived=2*len(cuts), reset_checks=2*len(resets),
                cells=resources["cells"], ports=ports)


def invoke(path, file, out, compiler, liberty, lock, rejected=False):
    command = [sys.executable, "-m", "xumi_tools", "extensions", "--extension", PKG, "--locked", lock,
               "--run", "ihp.sg13g2:dual", "--", path/TOP, "--lib", path/LEAF, "--timing", path/TIMING,
               "--relation", path/file, "--compiler", compiler, "--liberty", liberty, "--out", out]
    result = subprocess.run(command, capture_output=True, text=True, timeout=90)
    if rejected:
        require(result.returncode == 2 and not out.exists(), "unexpected delivery")
        return result.stderr
    require(result.returncode == 0, result.stderr[:500])
    return json.loads((out/"report.json").read_bytes())


def grade(key, path, out, compiler, liberty, lock, original=False):
    wanted = scope(key, path, original)
    results = {}
    for file in SCENARIOS:
        dest = out/Path(file).stem
        record = invoke(path, file, dest, compiler, liberty, lock)
        timing = json.loads((dest/"design.timing").read_bytes())
        if key.endswith("timing"):
            require(not timing["unconstrained_io"], "unconstrained port")
            rows = {row["port"]: row for row in timing["io_budgets"] if row.get("reset")}
            require(rows.keys() == wanted.keys() and all(row["edge"] == "rising" and len(row["sources"]) == 1
                    for row in rows.values()), "missing or duplicate reset source")
        else:
            require(set(timing["unconstrained_io"]) == wanted.keys(), "wrong budget source")
        results[file] = review(record, wanted, file == "reviewed.toml")
    return results
