"""Full products in isolation, in two callers and under source mutations."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..evidence import read_bytes
from ..rtl_map.audit import require, token
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest
from ..stage22.hardware import FORMATS, replay
from ..stage22.project import refusal
from ..stage46b.runner import simulate

REVISION = "e003526f4f0675336d97536fa7c2f56a2c6cc8bd27c949dec72cc7433100566e"
HERE = Path("experiments/stage46h")
EX = Path("examples/stage46h")
LIB = Path("stdlib/std")
MAC = Path("examples/mac")
PUBLIC = ("XUnsignedProduct", "XSignedProduct")
MEMBERS = (*PUBLIC, "XProductByte", "XProductJoin")
IMPORT = "std.product=stdlib/std/product.xdl"
APPS = {
    "Fir5": [Path("examples/dsp/Fir5.xdl")],
    "Mac2": [MAC/"Mac2.xdl", MAC/"Mac1.xdl"],
}
FAULTS = {
    "Products_A3_B3": (LIB/"XSignedProduct.xdl", "fix_a +% fix_b", "fix_a +% (fix_b & 0)",
                       (13, "after", "signed_full", 60, 4)),
    "Products_A1_B65": (EX/"Products.xdl", "unsigned_full = u.product", "unsigned_full = u.product & 18446744073709551615",
                        (12, "after", "unsigned_full", 1 << 64, 0)),
    "Mac2": (EX/"Mac1.xdl", "P.XSignedProduct", "P.XUnsignedProduct",
             (3, "after", "sum0", (1 << 32)-4, 1020)),
    "Fir5": (EX/"Fir5.xdl", "b = 111", "b = 110", (2, "after", "acc", 7104, 7040)),
}


def source(path):
    return read_bytes(REVISION, path)


def source_digests(files):
    return {str(p): sha256(source(p)).hexdigest() for p in files}


def paths(name, baseline):
    if name == "Products":
        main = [EX/"Products.xdl"]
    else:
        main = APPS[name].copy()
        if baseline:
            return main + [MAC/"Mul8.xdl"]
        main[-1] = EX/main[-1].name
    return main + [LIB/f"{n}.xdl" for n in ("product", *MEMBERS)]


def prepare(work, exe, name, baseline=False):
    files = paths(name, baseline)
    cmd = [exe, str(files[0])]
    for p in files:
        (work/p).parent.mkdir(parents=True, exist_ok=True)
        (work/p).write_bytes(source(p))
        if p != files[0] and p.parent != LIB:
            cmd += ["--lib", str(p)]
    if not baseline:
        cmd += ["--library", IMPORT]
    return cmd, files


def audit(work, cmd, files, case, variant):
    base = cmd[:cmd.index("-P")] if "-P" in cmd else cmd
    src = json.loads(success(invoke(work, base, "--emit", "sources")))
    hashes = {str(p): digest(work/p) for p in files}
    require({f["path"]: f["sha256"] for f in src["files"]} == hashes, "source drift")
    if variant != "baseline":
        binding, = src["bindings"]
        require((binding["key"], binding["library"], binding["local"]) ==
                ("std.product", "Product", "P"), "wrong library")
        flags = {row["name"]: row["public"] for row in src["files"]
                 if row.get("key") == "std.product" and row["kind"] == "module"}
        require(flags == {n: n in PUBLIC for n in MEMBERS}, "wrong visibility")
    data = success(invoke(work, cmd, "--emit", "netmap"))
    meta = json.loads(data)
    require(meta["sources"] == hashes, "stale netmap")
    graph = {}
    for name, unit in meta["definitions"].items():
        path = Path(unit["source"])
        lines = (work/path).read_bytes().splitlines()
        require(token(lines, unit["at"]).decode() == path.stem, "wrong module")
        if path.parent == LIB:
            suffix = "".join(f"${k}${v}" for k, v in unit["parameters"].items())
            require(name == f"std$product$${path.stem}{suffix}", f"wrong specialization {name}")
        graph[name] = {}
        for key, loc in unit["instances"].items():
            require(token(lines, loc["source"]).decode() == key, "wrong instance")
            graph[name][key] = loc["definition"]
    sites = {}
    def walk(path, name):
        sites[path] = name
        for label, child in graph[name].items():
            walk(path+"."+label, child)
    walk(case.name, case.name)
    require(sites == meta["paths"] and set(sites.values()) == graph.keys(), "unreachable definition")
    n = {"Mac2": 2, "Fir5": 5, "Products": 2}[case.name]
    count = lambda module: sum(Path(meta["definitions"][s]["source"]).stem == module for s in sites.values())
    if variant == "baseline":
        require(count("Mul8") == n, "missing baseline")
    else:
        signed = 1 if case.name == "Products" else 0 if (variant == "fault" and case.name == "Mac2") else n
        require(count("XSignedProduct") == signed and count("XUnsignedProduct") == n
                and count("XProductByte") == 8*n and count("XProductJoin") == 7*n, "wrong tree")
    return graph, meta["outputs"], sha256(data.encode()).hexdigest(), len(sites)-1


def execute(exe, orc, case, variant, quick):
    with TemporaryDirectory(prefix="xumi-product-") as tmp:
        work = Path(tmp)
        cmd, files = prepare(work, exe, case.name, variant == "baseline")
        fault = None
        if variant == "fault":
            path, old, new, fault = FAULTS[case.key]
            (work/path).write_text(edit((work/path).read_text(), old, new))
        for k, v in case.params.items():
            cmd += ["-P", f"{k}={v}"]
        graph, outputs, mapping, instances = audit(work, cmd, files, case, variant)
        (work/"vectors.jsonl").write_text(vectors_text(case))
        engines = {"interpreter": simulate(work, cmd, case, "interpreter", fault)}
        if orc:
            jit = [orc, *cmd[1:]]
            if case.params.get("A") == 65:
                width = max(129, 65+case.params["B"])
                engines["orc"] = refusal(work, [*jit, "--sim", "vectors.jsonl", "--engine", "orc"],
                                         "E_TARGET", f"got {width} bits")
            else:
                engines["orc"] = simulate(work, jit, case, "orc", fault)
        costs = {}
        if not quick:
            for target in FORMATS:
                text = success(invoke(work, cmd, "--emit", target))
                require(sha256(text.encode()).hexdigest() == outputs[target]["sha256"], "stale output")
                require("cell $mul " not in text, "unexpected multiplier primitive")
                costs[target] = replay(work, case, graph, target, text, fault, case.state_bits)
        return dict(samples=len(case.vectors), vectors=digest(work/"vectors.jsonl"), netmap=mapping,
                    first_difference=fault, state_bits=case.state_bits, engines=engines, cost=costs,
                    instances=instances, outputs={k: x["sha256"] for k, x in outputs.items()})


def boundaries(exe):
    with TemporaryDirectory(prefix="xumi-product-bad-") as tmp:
        work = Path(tmp)
        cmd, _ = prepare(work, exe, "Products")
        (work/"Native.xdl").write_bytes(source(HERE/"Native.xdl"))
        errors = {
            "unbound": refusal(work, cmd[:2], "E_IMPORT", "std.product"),
            "native": refusal(work, [exe, "Native.xdl"], "E_CONST", "compile-time"),
        }
        for p in "AB":
            errors[p] = refusal(work, [*cmd, "-P", f"{p}=0"], "E_PARAM", f"positive {p}")
        for name in MEMBERS:
            bad = [exe, "Bad.xdl", "--library", IMPORT]
            extra = "[B=66]" if name in PUBLIC else ""
            (work/"Bad.xdl").write_text("import std.product as P\nmodule Bad(in d: bit, out q: bit) { "
                                         f"inst x = P.{name}{extra}() drive q = d }}\n")
            if name in PUBLIC:
                errors[name] = refusal(work, bad, "E_CONSTRAINT", "B <= 65 failed")
            else:
                errors[name] = refusal(work, bad, "E_VISIBILITY", name)
        original = success(invoke(work, cmd, "--emit", "netmap"))
        (work/"map.json").write_text(original)
        path, old, new, _ = FAULTS["Products_A3_B3"]
        text = (work/path).read_text()
        (work/path).write_text(edit(text, old, new))
        verify = [*cmd, "--verify-map", "map.json"]
        errors["stale"] = refusal(work, verify, "E_STALE_MAP", "XSignedProduct.xdl")
        (work/path).write_text(text)
        success(invoke(work, verify))
        require(original == success(invoke(work, cmd, "--emit", "netmap")), "failed map recovery")
        return errors
