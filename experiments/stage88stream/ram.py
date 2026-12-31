"""Exercise traces inside a child memory with an image and real output files."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..evidence import read_bytes
from ..stage74.report import require
from ..stage79c.edge import DUP, STALE
from ..stage88map import FORMATS, OPTIONS
from ..stage88release import REV

TOP = """module Top(in clk:clock, in rst:bit, in addr:uint[3], out q:uint[8]) {
    sync rising(clk) reset high(rst) {
        inst reader = Ram(clk=clk, rst=rst, re=1, raddr=addr,
                          we=0, waddr=addr, wdata=0, mask=0)
        drive q = reader.q
    }
}
"""
TABLES = [(k, t) for k in ("rtlil", "gates") for t in ("cells", "wires")]


def ram_source():
    """Use the RC2 bytes that determine source positions in all 88-series maps."""
    return read_bytes(REV, "examples/storage/ram.xdl")


def cases(tree, owner):
    mismatch = STALE + "definitions"
    for fmt, table in TABLES:
        for mode in ("missing", "extra", "renamed", "null", "list", "row", "bool", "duplicate"):
            data = deepcopy(tree)
            target = data["definitions"][owner]["netlists"][fmt]
            rows = target[table]
            key = min(k for k in rows if "$" in k)
            name = f"{fmt}/{table}/{mode}"
            if mode == "missing":
                del rows[key]
            elif mode == "extra":
                rows["unmatched"] = rows[key]
            elif mode == "renamed":
                rows["unmatched"] = rows.pop(key)
            elif mode == "null":
                target[table] = None
            elif mode == "list":
                target[table] = []
            elif mode == "row":
                rows[key] = None
            elif mode == "bool":
                rows[key] = True
            else:
                # A repeated name must be rejected even if the last value matches.
                rows[key] = "PLACEHOLDER"
                real = tree["definitions"][owner]["netlists"][fmt][table][key]
                label = json.dumps(key)
                extra = label.replace("$", r"\u0024") + ": null, " + label + ": " + json.dumps(real)
                raw = json.dumps(data).replace(label + ': "PLACEHOLDER"', extra)
                require(json.loads(raw) == tree, name)
                yield name, raw, DUP + label
                continue
            yield name, json.dumps(data), mismatch
    data = deepcopy(tree)
    data["definitions"][owner]["netlists"]["gates"] = False
    data["outputs"] = {}
    yield "output", json.dumps(data), mismatch
    data["images"]["DATA"] = "wrong"
    yield "image", json.dumps(data), STALE + f"images for {owner}.cells"


def check_ram(programs):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        ram = ram_source().decode()
        (root / "Ram.xdl").write_text(ram.replace("depth D", "depth D init DATA"))
        (root / "Top.xdl").write_text(TOP)
        (root / "image").write_text("01\n02\n03\n04\n05\n")

        def call(*opts):
            args = ["Top.xdl", "--lib", "Ram.xdl", "--image", "DATA=image", *opts]
            runs = [subprocess.run([p, *args], cwd=root, capture_output=True, timeout=15)
                    for p in programs]
            a, b = [(r.returncode, r.stdout, r.stderr) for r in runs]
            require(a == b, ("CLI mismatch", opts))
            return a

        report = {}
        for mode, extra in (("comments", []), ("plain", ["--no-source-comments"])):
            files = {}
            for fmt in (*FORMATS, "netmap"):
                status, output, err = call("--emit", fmt, *extra)
                require(status == 0 and output and not err, (fmt, err))
                (root / fmt).write_bytes(output)
                files[fmt] = sha256(output).hexdigest()
            tree = json.loads((root / "netmap").read_bytes())
            owner = tree["paths"]["Top.reader"]
            child = tree["definitions"][owner]
            site = child["memories"]["cells"]["rtlil"]
            cell = child["netlists"]["rtlil"]["cells"][site["name"]]
            line = (root / "rtlil").read_text().splitlines()[site["line"] - 1]
            require(site["line"] == cell["line"] and line.strip() == "cell $mem_v2 " + site["name"],
                    "wrong memory line")
            status, out, err = call(*OPTIONS, *extra)
            require(status == 0 and not err and json.loads(out) == dict(
                ok=True, top="Top", verified=["map", *FORMATS]), "active")
            checks = {}
            report[mode] = dict(files=files, memory=site, reply=out.decode(), checks=checks)
            for name, raw, expected in cases(tree, owner):
                (root / "netmap").write_text(raw)
                status, out, err = call(*OPTIONS, *extra)
                require(status == 1 and not out and expected.encode() in err, (name, err))
                checks[name] = dict(input=sha256(raw.encode()).hexdigest(), error=err.decode())
        return report
