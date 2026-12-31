"""Cross-check expanded IR, netmap and isolated queue synthesis on bank replication."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...stage7a.runner import check_hierarchy, invoke, success
from ...stage7d.check_session import request
from ...stage7d.long_session import apply, encode
from ...stage8b.hardware.audit import flops, mapped, shape
from ...syntax.verify_rtl import run, yosys_read
from ...tiny_tpu.full.hardware import CHILDREN
from ..project import materialize
from . import QUEUE, steps
from .session import fingerprint, session

TARGETS = ("sv", "v", "rtlil", "gates")
GRAPH = dict(CHILDREN, Conv=dict(queue="TileQueue", core="TinyTpu", back="Writeback",
                                **{f"r{i}": "Accumulate" for i in range(4)}),
             Accumulate={}, TileQueue={}, Writeback={"convert": "Quant"}, Quant={})


def inventory(art, files, count):
    meta, units = art["netmap"], art["ir"]["definitions"]
    for graph in (units, meta["definitions"]):
        check_hierarchy(graph, GRAPH)
    paths = {}
    pending = [("Conv", "Conv")]
    while pending:
        path, mod = pending.pop()
        paths[path] = mod
        pending.extend((f"{path}.{child}", name) for child, name in GRAPH[mod].items())
    if (paths != meta["paths"] or meta["sources"] != {k: fingerprint(v) for k, v in files.items()}
            or meta["timing"]["sta"] != "not_run" or meta["timing"]["clocks"]):
        raise ValueError("missing instance or stale source")
    nodes = signals = registers = bits = 0
    refs = Counter()
    for path, name in paths.items():
        unit = units[name]
        if name not in ("Quant", "Mul8"):
            domain, = unit["domains"].values()
            rst = domain["reset"]
            if (domain["clock"], domain["edge"], rst["signal"], rst["active_high"],
                    rst["mode"]) != ("clk", "rising", "rst", True, "sync"):
                raise ValueError(f"{path}: different clock domain")
        if name != "TileQueue" and unit.get("memories"):
            raise ValueError(f"unexpected memory in {path}")
        nodes += len(unit["nodes"])
        signals += len(unit["signals"])
        refs.update(f"{path}.{n['signal']}" for n in unit["nodes"] if n["op"] == "ref")
        for signal in unit["signals"].values():
            if signal["role"] == "register":
                registers += 1
                bits += signal["width"]
    mem = units["TileQueue"]["memories"]
    mapped_banks = meta["definitions"]["TileQueue"]["memories"]
    if len(mem) != count or mem.keys() != mapped_banks.keys():
        raise ValueError("wrong bank count")
    locations = {}
    for name, bank in mem.items():
        loc = mapped_banks[name]
        src = bank["at"]
        row = files[QUEUE].splitlines()[src["line"]-1]
        if (row[src["column"]-1:src["end_column"]-1] != name or loc["source"] != src
                or (bank["width"], bank["depth"], bank["image"]) != (32, 2, None)
                or loc["read"]["address"]["references"] != ["front"]
                or loc["write"]["address"]["references"] != ["fill"]
                or bank["read"]["mode"] != "read_now" or not bank["write"]
                or len(loc["gates"]["words"]) != 2):
            raise ValueError(f"wrong bank or stale location: {name}")
        locations[name] = src["line"]
    return dict(files=len(files), children=len(paths)-1, specializations=len(units),
                definitions=len({u["module"] for u in units.values()}),
                copies=dict(Counter(paths.values())), max_depth=max(p.count(".") for p in paths),
                child_path_bytes=sum(len(p.encode()) for p in paths if p != "Conv"),
                max_ref_fanout=max(refs.values()), nodes=nodes, signals=signals, clock_domains=1,
                registers=registers, register_bits=bits, memory_bits=count*64, bank_lines=locations)


def verify(work, command, art, changed):
    """Refuse both cross-products of old and new inputs, map and hardware."""
    def reject(code, *args):
        out = invoke(work, command, "--verify-map", "map", *args)
        if out.returncode != 1 or out.stdout or code not in out.stderr:
            raise ValueError(f"expected {code}: {out.stderr}")

    if changed:
        reject(f'E_STALE_MAP: RTL map mismatch in sources for Conv (changed input "{changed}")')
    (work/"map").write_text(encode(art["netmap"]))
    args, outputs = [], {}
    for target in TARGETS:
        opt = [f"--verify-{target}", target]
        if changed:
            reject(f"E_STALE_RTL: {target} ", *opt)
        args.extend(opt)
        text = art[target]
        (work/target).write_text(text)
        if fingerprint(text) != art["netmap"]["outputs"][target]["sha256"]:
            raise ValueError(f"{target}: wrong export fingerprint")
        outputs[target] = dict(bytes=len(text.encode()), sha256=fingerprint(text))
    verified = success(invoke(work, command, "--verify-map", "map", *args))
    if json.loads(verified) != dict(ok=True, top="Conv", verified=["map", *sorted(TARGETS)]):
        raise ValueError("incomplete verification")
    return outputs


def shared_bits(post, gates):
    """Count equal output bit IDs, not just identical counts of synthesized cells."""
    wires = post["netnames"]
    outputs = {cell["connections"]["Q"][0] for cell in post["cells"].values()
               if "DFF" in cell["type"]}

    def bits(key):
        names = [f"xumi${key}${addr}" if gates else f"{key}[{addr}]" for addr in range(2)]
        return [b for name in names for b in wires.get(name, {}).get("bits", [])]

    a, b = bits("act0"), bits("mirror")
    if len(a) != 64 or len(b) != 64:
        return None  # Some versions discard alias names.
    return len({x for x, y in zip(a, b) if x == y and x in outputs})


def synth_queue(work, art, target, count):
    """Retain only the real queue from the full export. Count before and after synth."""
    rtl = target in ("sv", "v")
    read = yosys_read(target) if rtl else "read_rtlil dut.il"
    (work/("dut." + (target if rtl else "il"))).write_text(art[target])
    collect = "proc; memory_share; memory_collect; opt_clean;" if rtl else ""
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top TileQueue; design -save src; {collect} "
        "check -assert; write_json raw.json; design -load src; "
        "synth -top TileQueue -flatten -noabc; check -assert; scc -expect 0; write_json post.json")
    raw, post = [json.loads((work/f"{stem}.json").read_bytes())["modules"]["TileQueue"]
                 for stem in ("raw", "post")]
    cells = raw["cells"]
    banks = {k: v for k, v in cells.items() if v["type"].startswith("$mem")}
    if len(banks) != (0 if target == "gates" else count):
        raise ValueError("missing or duplicated physical bank")
    for key, cell in banks.items():
        if shape(SimpleNamespace(width=32, depth=2), dict(cells={key: cell}, ports=raw["ports"])):
            raise ValueError("unexpected synchronous read")
    state = flops(cells.values())
    if state + len(banks)*64 != 14 + count*64:
        raise ValueError("unexpected register count before synthesis")
    result = mapped(post)
    names = post["netnames"]
    front = set(names["front"]["bits"])
    extra = [key for key, net in names.items() if "$rdreg" in key
             and not front.intersection(net["bits"])]
    return dict(raw_banks=len(banks), raw_flops=state, mapped_flops=result["flops"],
                shared_bits=shared_bits(post, target == "gates") if count == 9 else None,
                separate_read_address=sorted(extra),
                mapped_comb=result["cells"]-result["flops"])


def resources(binary):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        command = materialize(work, binary)
        files = {p.name: p.read_text() for p in work.glob("*.xdl")}
        msg = dict(version=1, top="Conv.xdl", libs=command[3::2], emit=["ir", "netmap", *TARGETS])
        results = {}
        previous = files
        with session(work, binary) as warm:
            for label, current, expected in [("base", files, set(GRAPH)), *steps(files)]:
                if label.startswith(("bad_", "fix_")):
                    continue
                apply(work, previous, current)
                first = request(warm, msg)
                with session(work, binary) as cold:
                    clean = request(cold, msg)
                if (not first["ok"] or not clean["ok"] or set(first["rebuilt"]) != expected
                        or set(first["reused"]) != set(GRAPH) - expected
                        or encode(first["artifacts"]) != encode(clean["artifacts"])):
                    raise ValueError(f"{label}: wrong scope, artifacts or diagnostic")
                art = first["artifacts"]
                count = 9 if label == "mirror" else 8
                changed = [k for k in current if current[k] != previous[k]]
                if label != "base" and len(changed) != 1:
                    raise ValueError(f"{label} should change just one file")
                outputs = verify(work, command, art, changed[0] if changed else None)
                record = dict(inventory=inventory(art, current, count), outputs=outputs,
                              sources=art["netmap"]["sources"], artifacts_sha256=fingerprint(encode(art)))
                if label.startswith("undo_"):
                    if record != results["base"]:
                        raise ValueError(f"{label}: rollback differs from baseline")
                else:
                    results[label] = record
                previous = current
                if label in ("base", "mirror"):
                    results[f"{label}_queue"] = {t: synth_queue(work, art, t, count) for t in TARGETS}
    return results
