"""Remove exactly one abstraction from either fixed native program at a time."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..baselines.runner import FORMATS, hardware
from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest
from ..stage13.hardware import logic
from . import HERE, case
from .__main__ import recorded
from .faults import mutations
from .plain import source
from .runner import hierarchy, signature, simulate

ARMS = ("native", "struct", "enum", "fn", "generate", "interface")
MODELS = (("PatchRange", 9), ("ClaimSet", 8))


def unroll(text, video, n):
    left, rest = text.split("        for i in N {\n")
    _, right = rest.split("        }\n        let "+("span:" if video else "picked ="), 1)
    lines = []
    for i in range(n):
        if video:
            lines.append(f"let pixel{i} = slice(src.data, {8*i+7}, {8*i})")
            for var, fn in (("lo", "smaller"), ("hi", "larger")):
                expr = f"{fn}({var}{i-1}, pixel{i})" if i else "pixel0"
                lines.append(f"let {var}{i} = {expr}")
        else:
            lines.append(f"let active{i} = eligible & shl(unit, {i})")
            expr = f"prefer(first{i-1}, active{i})" if i else "active0"
            lines.append(f"let first{i} = {expr}")
    right = ("let span:" if video else "let picked =")+right
    return left+"".join("        "+line+"\n" for line in lines)+"        "+right.replace("[N - 1]", str(n-1))


def isolate(c, arm):
    text = source(c, "native")
    video = c.name == "PatchRange"
    if arm == "native":
        return text
    if arm == "generate":
        return unroll(text, video, c.params["N"])
    text = "".join(line for line in text.splitlines(keepends=True)
                   if not line.startswith("    "+arm+" "))
    if arm == "struct":
        if video:
            text = edit(text, "span: Span = Span(dark = lo[N - 1], bright = hi[N - 1])",
                        "span = cat(lo[N - 1], hi[N - 1])")
            return text.replace("span.bright", "slice(span, 7, 0)").replace(
                "span.dark", "slice(span, 15, 8)").replace("pack(span)", "span")
        text = edit(text, "claim: Claim = Claim(winner = picked, remaining = eligible ^ picked)",
                    "claim = cat(picked, eligible ^ picked)")
        return text.replace("claim.winner", "slice(claim, 2 * N - 1, N)").replace(
            "claim.remaining", "slice(claim, N - 1, 0)").replace("pack(claim)", "claim")
    if arm == "enum":
        ty, tags = (("Contrast", ("Flat", "Gentle", "Strong")) if video
                    else ("Load", ("Empty", "Single", "Contended")))
        for i, name in enumerate(tags):
            text = text.replace(ty+"."+name, str(i))
        return text.replace(": "+ty+" =", ": uint[2] =").replace("pack(status_q)", "status_q")
    if arm == "fn":
        if video:
            for fn, var, op in (("smaller", "lo", "<"), ("larger", "hi", ">")):
                text = edit(text, f"{fn}({var}[i - 1], pixel[i])",
                            f"{var}[i - 1] {op} pixel[i] ? {var}[i - 1] : pixel[i]")
            return text
        return edit(text, "prefer(first[i - 1], active[i])",
                    "first[i - 1] != 0 ? first[i - 1] : active[i]")
    require(arm == "interface", arm)
    a, b = text.index("    in clk:"), text.index(") {")
    ordinary = source(c, "plain")
    text = text[:a]+ordinary[ordinary.index("    in clk:"):ordinary.index(") where")]+text[b:]
    return text.replace("src.", "src_").replace("dst.", "dst_")


def assess(exe, jit, ref, c, arm, faulty):
    with TemporaryDirectory(prefix="public52-") as d:
        path = Path(d)
        name = c.name+".xum"
        cmd = [exe, name, "-P", f'N={c.params["N"]}']
        text = isolate(c, arm)
        fault = None
        if faulty:
            _, old, new, fault = mutations(c, "plain" if arm == "interface" else "native")["stall"]
            text = edit(text, old, new)
        (path/name).write_text(text)
        (path/"vectors.jsonl").write_text(vectors_text(c))
        contract = signature(path, cmd, c)
        meta, graph, expected = hierarchy(path, cmd, c)
        require(contract == ref["signature"] and digest(path/"vectors.jsonl") == ref["vectors"], name)
        runs = {engine: simulate(path, [bin, *cmd[1:]], engine, c, fault)
                for engine, bin in (("interpreter", exe), ("orc", jit))}
        require(runs["interpreter"] == runs["orc"], "engine mismatch")
        if fault:
            require(runs["orc"]["driver"] == meta["drivers"][fault[2]], "wrong driver")
        else:
            require(runs == ref["engines"], "changed trace")
        hw = {}
        for fmt in FORMATS:
            out = success(invoke(path, cmd, "--emit", fmt))
            raw = hardware(path, SimpleNamespace(GRAPH=graph), c, fmt, out, fault, c.state_bits)
            require(raw["sha256"] == expected[fmt]["sha256"], "stale map")
            module = json.loads((path/"mapped.json").read_bytes())["modules"][c.name]
            ports = module["ports"]
            ports.update(ready_in=ports["src_ready"], ready_out=ports["dst_ready"])
            hw[fmt] = dict(sha256=raw["sha256"], **logic(module))
            if arm == "native":
                require(all(ref["hardware"][fmt][k] == v for k, v in hw[fmt].items()), "changed baseline")
        ir = json.loads(success(invoke(path, cmd, "--emit", "ir")))
        bits = sum(s["width"] for s in ir["signals"].values() if s["role"] == "register")
        require(bits == c.state_bits, "changed state")
        for fmt in FORMATS:
            for metric in ("flops", "combinational", "depth", "ready_depth"):
                require(hw[fmt][metric] == ref["hardware"][fmt][metric], (c.key, arm, fmt, metric))
        return dict(source=digest(path/name), vectors=ref["vectors"], samples=len(c.vectors),
                    lines=meta["lines"][name], nodes=len(ir["nodes"]), state=bits,
                    engines=runs, fault=list(fault) if fault else None, hardware=hw, netmap=meta["netmap"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--orc", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    exe, jit = args.compiler.resolve(strict=True), args.orc.resolve(strict=True)
    programs = dict(compiler=digest(exe), orc=digest(jit))
    saved, jobs, results = recorded(), {}, {}
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for top, n in MODELS:
            c, _ = case(top, n)
            for arm in ARMS:
                for mode in ("correct", "stall"):
                    ref = saved["rows"][f"{c.key}/native/{mode}"]
                    jobs[f"{c.key}/{arm}/{mode}"] = pool.submit(
                        assess, exe, jit, ref, c, arm, mode == "stall")
        for key, job in jobs.items():
            results[key] = job.result()
            print(key, "ok", flush=True)
    require(programs == dict(compiler=digest(exe), orc=digest(jit)), "program changed")
    report = dict(programs=programs, cases=results)
    if args.json:
        args.json.write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    if args.compare:
        previous = json.loads((HERE/"isolated.json").read_bytes())
        print("different builds", programs != previous["programs"])
        require(results == previous["cases"], "changed isolated replay")


if __name__ == "__main__":
    main()
