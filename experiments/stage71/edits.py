"""Edit one on-disk project in a V1 process and compare each reply to a fresh process."""
from hashlib import sha256
import json
from pathlib import Path
from subprocess import PIPE, Popen, run
from tempfile import TemporaryDirectory

from ..evidence import read_bytes
from ..stage52compat.__main__ import FULL
from . import FORMATS, archive, fingerprint, require, save

WORD = read_bytes(archive.REVISION, "experiments/stage71/Arithmetic.xdl").decode()
NATIVE = read_bytes(archive.REVISION, "examples/native/BlockFold.xdl").decode()
COUNTER = read_bytes(archive.REVISION, "examples/counter/next.xdl").decode()
EVENT = read_bytes(archive.REVISION, "examples/storage/event.xdl").decode()
TIMING = """timing for Counter {
    clock clk = 10ns
    reset rst relative rising(clk) min -1ps max 200ps
}"""
PACKAGE = """schema=1
name="local"
version="1.0.0"
[files]
index="logic.xum"
body="Flip.xum"
[libraries]
logic="index"
"""
IMPORT = """import local.logic as L
module Top(in d: bit, out y: bit) {
    inst core = L.Flip(d=d)
    drive y = core.y
}"""
FOR = """module Pick(in v: bit, out y: bit) {
    for i in 0 { let never[i] = missing }
    if 1 == 1 { let selected = v } else { let unused = missing }
    drive y = selected
}"""
PAIR = """module Pair(in a: bit, in b: bit, out x: bit, out y: bit) {
    drive x = a
    drive y = b
}"""


def setup(work):
    for where in ("first/local", "other/local", "extension"):
        folder = work/where
        folder.mkdir(parents=True)
        (folder/"logic.xum").write_text('library Logic { export Flip from "Flip.xum" }')
        (folder/"Flip.xum").write_text("module Flip(in d: bit, out y: bit) { drive y = !d }")
    (work/"extension/package.toml").write_text(PACKAGE)
    (work/"pair.jsonl").write_text('{"inputs":{"a":1,"b":0}}\n')
    (work/"flip.jsonl").write_text('{"inputs":{"d":1},"expect":{"y":0}}\n')
    (work/"short.jsonl").write_bytes(read_bytes(archive.REVISION, "examples/native/short.jsonl"))


def requests(work):
    def case(name, text, **kwargs):
        (work/"Design.xum").write_text(text)
        return name, dict(version=1, top="Design.xum", emit=list(FULL), **kwargs)

    yield case("native", NATIVE, sim="short.jsonl")
    yield case("native-repeat", NATIVE, sim="short.jsonl")
    yield case("narrow", NATIVE, params={"N": 1})
    yield case("direction", NATIVE.replace("sink src", "source src"))
    yield case("index", NATIVE.replace("acc[N - 1]", "acc[N]"))
    yield case("shape", NATIVE, params={"N": 17})
    yield case("native-restore", NATIVE, sim="short.jsonl")
    yield case("empty", FOR)
    yield case("selected", FOR.replace("1 == 1", "1 == 0"))
    yield case("syntax", FOR.replace("unused = missing", "unused ="))
    yield case("empty-restore", FOR)
    yield case("pair", PAIR, sim="pair.jsonl")
    yield case("swapped", PAIR.replace("x = a", "x = b").replace("y = b", "y = a"), sim="pair.jsonl")
    yield case("pair-restore", PAIR, sim="pair.jsonl")
    yield case("arithmetic", WORD)
    yield case("width", WORD.replace("product: uint[8]", "product: uint[7]"))
    yield case("slice", WORD.replace("product, 7", "product, 8"))
    yield case("arithmetic-restore", WORD)
    yield case("domains", EVENT)
    yield case("cross", EVENT.replace("accept link(ready_out)", "accept link(valid_in)"))
    yield case("domains-restore", EVENT)
    for name, edge in (("timing", "rising"), ("edge", "falling"), ("timing-restore", "rising")):
        (work/"board.xumt").write_text(TIMING.replace("rising", edge))
        yield case(name, COUNTER, timing=["board.xumt"])
    yield case("root", IMPORT, library_roots=["first"], sim="flip.jsonl")
    yield case("loop", IMPORT.replace("d=d", "d=core.y"), library_roots=["first"])
    yield case("implicit", IMPORT)
    for tag, roots in (("duplicate", ["first", "other"]), ("reversed", ["other", "first"])):
        yield case(tag, IMPORT, library_roots=roots)
    yield case("root-restore", IMPORT, library_roots=["first"], sim="flip.jsonl")
    name, req = case("extension", IMPORT, extensions=["extension"], sim="flip.jsonl")
    req["emit"].append("extension-lock")
    yield name, req
    pinned = dict(req, extension_lock="pinned.json")
    yield "locked", pinned
    body = work/"extension/Flip.xum"
    original = body.read_text()
    body.write_text(original + "\n")
    yield "stale", pinned
    body.write_text(original)
    yield "locked-restore", pinned


# Stable code, file and exact primary span. Error messages are also compared hot/cold.
BAD = {
    "direction": ("E_NAME", 22, 33, 37), "index": ("E_NAME", 29, 34, 37),
    "shape": ("E_CONSTRAINT", 5, 3, 8), "selected": ("E_NAME", 3, 56, 63),
    "syntax": ("E_SYNTAX", 3, 56, 57), "width": ("E_TYPE", 6, 28, 32),
    "slice": ("E_RANGE", 10, 25, 31), "cross": ("E_CDC", 15, 21, 29),
    "edge": ("E_TIMING_TARGET", 3, 32, 35), "loop": ("E_COMB_LOOP", 3, 10, 14),
    "implicit": ("E_IMPORT", 1, 8, 19), "duplicate": ("E_LIBRARY", 1, 8, 19),
    "reversed": ("E_LIBRARY", 1, 8, 19), "stale": ("E_LOCK", 1, 1, 1),
}
FILES = {"edge": "board.xumt", "stale": "pinned.json"}


def reject(name, diagnostic, *, historical=False):
    code, line, start, end = BAD[name]
    # The sealed 71b reports record the original source and timing filenames.
    if historical:
        file = {"edge": "board.xdlt", "stale": "pinned.json"}.get(name, "Design.xdl")
    else:
        file = FILES.get(name, "Design.xum")
    expected = dict(file=file, line=line, column=start, end_column=end)
    require(diagnostic["code"] == code and diagnostic["primary"] == expected, (name, diagnostic))
    return dict(code=code, primary=expected, diagnostic=fingerprint(diagnostic))


def check_outputs(work, artifacts, top):
    from ..rtl_map.audit import token
    from ..stage8a.tracking import _contains

    mapping = artifacts["map"]
    netmap = artifacts["netmap"]
    ir = artifacts["ir"]
    units = ir["definitions"] if "definitions" in ir else {top: ir}
    require(mapping["definitions"].keys() == units.keys(), "missing definition")
    for key, value in mapping.items():
        if key != "format":
            _contains(netmap[key], value, key)
    for file, expected in mapping["sources"].items():
        require(sha256((work/file).read_bytes()).hexdigest() == expected, file)
    require(set(netmap["outputs"]) == set(FORMATS), "incomplete output map")
    for target in FORMATS:
        raw = artifacts[target].encode()
        expected = dict(sha256=sha256(raw).hexdigest(), lines=len(raw.splitlines()))
        require(expected == netmap["outputs"][target], (target, "unmapped output"))

    for kind in ("inputs", "outputs"):
        for port, sig in artifacts["signature"][kind].items():
            node = units[top]["signals"][port]
            signal = mapping["definitions"][top]["signals"][port]
            require(node["at"] == sig["at"] == signal["source"] and
                    node["width"] == sig["width"] == signal["msb"] - signal["lsb"] + 1, port)
            for target in ("sv", "v"):
                lines = artifacts[target].encode().splitlines()
                require(token(lines, signal[target]).decode() == port, (port, target))
                if kind == "outputs":
                    drive = signal["drivers"]["drive"]
                    require("drive" in node and token(lines, drive[target]).strip(), port)

    if top == "BlockFold":
        n = units[top]["parameters"]["N"]
        expected = {f"lane$gen${i}" for i in range(n)}
        require({s for s in units[top]["signals"] if s.startswith("lane$gen$")} == expected, top)
        require(artifacts["signature"]["inputs"]["src_data"]["width"] == 4*n, top)
    elif top == "Pick":
        require(set(units[top]["signals"]) == {"v", "y", "selected"}, "unused branch expanded")
    elif top == "Top":
        require(mapping["paths"] == {"Top": "Top", "Top.core": "local$logic$$Flip"}, top)
    elif top == "Counter":
        budget, = artifacts["timing"]["io_budgets"]
        keys = ("port", "clock", "edge", "register_bits", "min_ns", "max_ns")
        require(tuple(budget[k] for k in keys) == ("rst", "clk", "rising", 4, "-1/1000", "1/5"), budget)


def step(work, name, request, reply):
    require(reply["ok"] == (name not in BAD), (name, reply.get("diagnostic")))
    if name in BAD:
        require("artifacts" not in reply and "trace" not in reply, name)
        return reject(name, reply["diagnostic"])
    artifacts = reply["artifacts"]
    require(set(artifacts) == set(request["emit"]), name)
    check_outputs(work, artifacts, reply["top"])
    if name == "extension":
        save(work/"pinned.json", artifacts["extension-lock"])
    if name == "native-repeat":
        require(not reply["rebuilt"] and reply["reused"] and reply["plan_reused"], "cold repeat")
    if "sim" in request:
        rows = [json.loads(row) for row in (work/request["sim"]).read_text().splitlines()]
        if request["sim"] == "pair.jsonl":
            wanted = [{"x": 0, "y": 1} if name == "swapped" else {"x": 1, "y": 0}]
        else:
            wanted = [row["expect"] for row in rows]
        got = reply["trace"]
        require([row["after"] for row in got[:-1]] == wanted and
                got[-1] == dict(engine="interpreter", samples=len(rows), status="ok",
                                checked=sum("expect" in row for row in rows)), (name, got))
    # Extension source identities are absolute. Only canonicalize these two
    # file names after all original metadata, bytes and hot/cold replies match.
    if "extension-lock" in artifacts:
        canonical = json.dumps(artifacts)
        for leaf in ("logic.xum", "Flip.xum"):
            path = str(work/"extension"/leaf)
            require(path in artifacts["map"]["sources"], "missing extension source")
            canonical = canonical.replace(json.dumps(path), json.dumps(f"$ROOT/extension/{leaf}"))
        artifacts = json.loads(canonical)
    return dict(top=reply["top"], artifacts=fingerprint(artifacts),
                observations=fingerprint(reply.get("trace")))


def check(compiler, out):
    rows = {}
    cmd = [compiler, "--session-v1"]
    with TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        setup(work)
        with Popen(cmd, cwd=work, stdin=PIPE, stdout=PIPE, stderr=PIPE) as proc:
            try:
                for name, request in requests(work):
                    raw = json.dumps(request).encode() + b"\n"
                    cold = run(cmd, input=raw, cwd=work, capture_output=True, timeout=30)
                    require(cold.returncode == int(name in BAD) and not cold.stderr,
                            (name, cold.stderr[:300], cold.stdout[:300]))
                    proc.stdin.write(raw)
                    proc.stdin.flush()
                    hot = json.loads(proc.stdout.readline())
                    fresh = json.loads(cold.stdout)
                    for key in ("plan_reused", "reused", "rebuilt", "timing_rebound"):
                        fresh.pop(key, None)
                    result = {k: v for k, v in hot.items()
                              if k not in ("plan_reused", "reused", "rebuilt", "timing_rebound")}
                    require(fingerprint(fresh) == fingerprint(result), (name, "hot/cold disagreement"))
                    row = step(work, name, request, hot)
                    if name.endswith(("-repeat", "-restore")):
                        require(row == rows[name.split("-")[0]], (name, "failed recovery"))
                    rows[name] = row
            finally:
                proc.stdin.close()
            require(proc.wait(timeout=30) == 1 and not proc.stderr.read() and not proc.stdout.read(),
                    "V1 session did not preserve failure status")
    require(rows["duplicate"] == rows["reversed"], "root order changed diagnostic")
    require(rows["pair"]["observations"] != rows["swapped"]["observations"], "missed swap")
    return rows
