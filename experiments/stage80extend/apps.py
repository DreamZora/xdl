"""Isolate XExtend in two existing designs and rerun their original oracles."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from xumi_tools.project import resolve
from xumi_tools.project.manifest import library_flags
from ..stage5.runner import edit
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7d.measure import digest
from ..stage8b.hardware.runner import TARGETS
from ..stage8b.simulation.runner import events
from ..stage8b.simulation.trace import implicit, samples
from ..stage13.hardware import logic
from ..stage26dsp.__main__ import equal, fingerprint, interface
from ..stage26dsp.cases import HERE, ROOT, corpus, fault_edit, graph
from ..stage26dsp.hardware import hardware


def inline(text, data, hierarchy):
    fir = data.name == "fir"
    top = data.case.top
    width = 16 if fir else 8
    field = ".sign_ext" if fir else ".zero_ext"
    if not fir:
        text = edit(text, "import std.numeric as Num\n", "")
        text = edit(text, "inst nw =", "let padding: uint[3] = 0\n        inst nw =")
    specialization = f"std$numeric$$XExtend$W${width}$E$3"
    sites = [k for k, v in hierarchy[top].items() if v == specialization]
    equal(len(sites), 5 if fir else 8, "extension count")
    for name in sites:
        del hierarchy[top][name]
        prefix = f"inst {name} = Num.XExtend[W = {width}, E = 3](data_in = "
        site, = [line.strip() for line in text.splitlines() if line.strip().startswith(prefix)]
        source = site[len(prefix):-1]
        bit = f"bit_at({source}, 15)"
        high = f"cat({bit}, cat({bit}, {bit}))" if fir else "padding"
        text = edit(text, site, f"let {name} = cat({high}, {source})")
        text = re.sub(r"\b" + re.escape(name + field) + r"\b", name, text)
    del hierarchy[specialization]
    return text


def measure(compiler, orc, data, mode, tmp):
    unit = resolve(HERE / data.name / "xdl.toml", compiler=compiler)
    work = tmp / unit.manifest.parent.relative_to(ROOT)
    libraries = unit.library_paths()
    for path in unit.files():
        dest = tmp / path.relative_to(ROOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(path.read_bytes())
    src = work / unit.source.name
    hierarchy = graph(data.name, True)
    fault = expected = None
    if mode in ("direct", "only"):
        # Hold rounding and saturation at the original engineering implementation.
        original = (ROOT / data.sources[0]).read_text()
        current = src.read_text()
        del hierarchy["Fir5"]["rounded"], hierarchy["Fir5"]["clip"]
        del hierarchy["std$numeric$$XRoundEven$W$19$F$7"], hierarchy["std$numeric$$XNarrow$W$13$N$8"]
        if mode == "direct":
            del libraries["std.numeric"]
            for n in range(5):
                del hierarchy["Fir5"][f"ext{n}"]
            del hierarchy["std$numeric$$XExtend$W$16$E$3"]
            src.write_text("import dsp.multiply as M\n"+original.replace("= Mul8(", "= M.Mul8("))
        else:
            src.write_text(current[:current.index("// Keep")] + original[original.index("// Floor"):])
    elif mode == "explicit":
        src.write_text(inline(src.read_text(), data, hierarchy))
        if data.name == "video":
            del libraries["std.numeric"]
    elif mode == "zero_extend":
        fault = mode
        _, old, new, expected = fault_edit(data, fault, True)
        src.write_text(edit(src.read_text(), old, new))
    cmd = [compiler, src.name, *library_flags(libraries)]

    def emit(kind):
        return json.loads(success(invoke(work, cmd, "--emit", kind)))

    widths = data.case.ports[1]
    output = events(work, cmd, data.rows, widths, expected=expected)
    result = dict(events=fingerprint(output), source=digest(src), hardware={})
    if fault:
        result["first"] = list(expected)
    else:
        (work / "trace.jsonl").write_text(samples(data.rows))
        out = success(invoke(work, cmd, "--sim", "trace.jsonl"))
        implicit(data.rows, widths, out)
        result.update(sim=fingerprint(out), signature=interface(emit("signature")))
        jit = invoke(work, [orc, *cmd[1:]], "--sim", "trace.jsonl", "--engine", "orc")
        if data.name == "fir":
            equal(success(jit), out.replace('"engine":"interpreter"', '"engine":"orc"'), "ORC trace")
            result["orc"] = fingerprint(jit.stdout)
        else:
            equal((jit.returncode, jit.stdout), (1, ""), "ORC rejection")
            equal("E_TARGET: LLVM ORC does not support memory recent" in jit.stderr, True, "ORC scope")
            result["orc"] = "E_TARGET: memory recent"
    top = data.case.top
    meta = emit("netmap")
    check_hierarchy(meta["definitions"], hierarchy)
    paths = {top: top, **{f"{top}.{k}": v for k, v in hierarchy[top].items()}}
    equal(meta["paths"], paths, "active paths")
    equal(meta["sources"], {p: digest(work / p) for p in meta["sources"]}, "sources")
    ir = emit("ir")["definitions"]
    check_hierarchy(ir, hierarchy)
    bits = sum(s["width"] for node in paths.values() for s in ir[node]["signals"].values()
               if s["role"] == "register")
    equal(bits, 52 if data.name == "fir" else 150, "register bits")
    result.update(register_bits=bits, sources=meta["sources"], paths=paths)
    for target in TARGETS:
        report = hardware(work, cmd, data, hierarchy, target, meta, fault)
        cost = logic(json.loads((work / "mapped.json").read_bytes())["modules"][top])
        equal(cost["flops"], report["flops"], "flop count")
        result["hardware"][target] = report | cost
    return result


def run(compiler: Path, orc: Path):
    compiler = compiler.resolve(strict=True)
    inputs = {name: corpus(name) for name in ("fir", "video")}

    def check(name, mode):
        with TemporaryDirectory() as tmp:
            return measure(compiler, orc, inputs[name], mode, Path(tmp))

    result = {}
    with ThreadPoolExecutor(3) as pool:
        jobs = {(name, mode): pool.submit(check, name, mode)
                for name in inputs for mode in (["direct", "only", "library", "explicit", "zero_extend"]
                             if name == "fir" else ["library", "explicit"])}
        for name, data in inputs.items():
            pair = {mode: job.result() for (key, mode), job in jobs.items() if key == name}
            for field in ("events", "sim", "signature", "register_bits"):
                for mode in set(pair) - {"zero_extend"}:
                    equal(pair["library"][field], pair[mode][field], field)
            for key, ref in [("library", "explicit")] + ([("only", "direct")] if name == "fir" else []):
                for fmt in TARGETS:
                    for stat in ("flops", "combinational", "depth"):
                        equal(pair[key]["hardware"][fmt][stat], pair[ref]["hardware"][fmt][stat], stat)
            result[name] = dict(samples=data.details["samples"], oracle=data.details["sha256"], **pair)
    return result
