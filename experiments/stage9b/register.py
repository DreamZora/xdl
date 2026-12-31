"""Real Xumi replay, binding generation, control truth table and mapped fan-in."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..project_manifest.__main__ import digest, invoke, replay, snapshot
from ..project_manifest.targets import resolve
from . import HERE, hash_file, identifier, model, require
from .binding import bind, estimate, select


def simulate(work, rtl, *, library=None, macros=(), expected=()):
    command = ["iverilog", "-g2012", "-s", "RegisterTest", "-o", "run"]
    command += ["-D"+identifier(m) for m in macros]
    if library:
        command.append(library)
    invoke(work, command, rtl, HERE/"register.sv")
    lines = invoke(work, ["vvp", "run"]).decode().splitlines()
    require(len(lines) == 16, "E_INCOMPLETE", rtl)
    mismatches = []
    for index, line in enumerate(lines):
        label, number, q = line.split()
        require((label, number) == ("CASE", str(index)) and q in ("0", "1"),
                "E_OBSERVATION", line)
        old, rst, en, data = [index >> k & 1 for k in (3, 2, 1, 0)]
        want = 0 if rst else data if en else old
        if want != int(q):
            mismatches.append(index)
    require(mismatches == list(expected), "E_SIM", f"{rtl} mismatches {mismatches}")
    return dict(matched=16-len(mismatches), mismatches=mismatches)


def synth(work, target, candidate, site):
    command = ("read_verilog bound.v; synth_ice40 -top SampleTop -noabc -noabc9 "
               "-json cells.json; write_verilog -noattr mapped.v")
    invoke(work, ["yosys", "-q", "-p", command])
    top = json.loads((work/"cells.json").read_bytes())["modules"]["SampleTop"]
    ports = {name: p["bits"] for name, p in top["ports"].items()}
    cells = {k: v for k, v in top["cells"].items() if v["type"] != "$scopeinfo"}
    mapped = site["path"].split(".", 1)[1]
    require(len(cells) == 2 and mapped in cells, "E_CELLS", sorted(cells))
    reg = cells.pop(mapped)
    lut_name, lut = cells.popitem()
    require(reg["type"] == candidate["cell"] and lut["type"] == target.toolchain.config["lut_cell"],
            "E_CELLS", [reg["type"], lut["type"]])
    terms = candidate["inputs"]
    links = lut["connections"]
    pin = candidate["probe_pin"]
    expected = {name: ports[v[0]] if name != pin else links["O"] for name, v in terms.items()}
    expected.update({k: ports[v] for k, v in candidate["outputs"].items()})
    require(reg["connections"] == expected, "E_PIN", mapped)
    init = int(lut["parameters"]["LUT_INIT"], 2)
    truth = []
    for rst in (0, 1):
        for enable in (0, 1):
            values = {"0": 0, "1": 1, ports["enable"][0]: enable, ports["rst"][0]: rst}
            index = sum(values[links[f"I{i}"][0]] << i for i in range(4))
            truth.append(init >> index & 1)
    require(truth == [0, 1, 1, 1], "E_LUT", truth)
    return dict(command=command, ports=ports, register=mapped, pins=reg["connections"],
                compensation=lut_name, lut=links, truth=truth, init=init, rtl=hash_file(work/"mapped.v"))


def register(manifest, compiler, external, cache, keep=None):
    with TemporaryDirectory() as tmp:
        work, inputs = snapshot(manifest, Path(tmp))
        target = resolve(work/manifest.name)
        config = target.primitive.config
        tools = target.toolchain.config
        candidate = select(target)
        library = model(target, candidate, external)
        reference = replay(work, inputs, compiler)
        cmd = [compiler, inputs["source"], "--lib", *inputs["libs"]]
        require(len(inputs["libs"]) == 1 and not inputs["params"] and not inputs["timing"],
                "E_DESIGN", manifest.name)
        rtl = invoke(work, cmd, "--emit", "v")
        graph, mapping, timing = [json.loads(invoke(work, cmd, "--emit", fmt))
                                  for fmt in ("ir", "map", "timing")]
        require(reference["ir_sha256"] == digest(graph) and reference["timing_sha256"] == digest(timing),
                "E_STALE_RTL", manifest.name)
        require(all(inputs["sha256"].get(k) == v for k, v in mapping["sources"].items()),
                "E_STALE_RTL", manifest.name)
        require(reference["traces"]["controls"]["samples"] == 48, "E_INCOMPLETE", "controls")
        key = digest([inputs["digests"], mapping, hash_file(library), reference["compiler"]])
        fresh = bind(config, candidate, rtl.decode(), graph, mapping, timing)
        hit = key in cache
        bound, site = cache.setdefault(key, fresh)
        require((bound, site) == fresh, "E_STALE_BINDING", manifest.name)

        (work/"original.v").write_bytes(rtl)
        (work/"bound.v").write_text(bound)
        options = dict(library=library, macros=tools["defines"])
        tests = dict(original=simulate(work, "original.v"), bound=simulate(work, "bound.v", **options))
        result = dict(target=target.lock()["selected"], lock=digest(target.lock()),
                      key=key, binding=site, model=hash_file(library), estimate=estimate(target),
                      bound=hash_file(work/"bound.v"), rtl=sha256(rtl).hexdigest(),
                      mapping=digest(mapping), tests=tests, traces=reference["traces"])
        if "probe_pin" in candidate:
            faulty = deepcopy(candidate)
            faulty["inputs"][faulty["probe_pin"]] = ["enable"]
            raw, _ = bind(config, faulty, rtl.decode(), graph, mapping, timing)
            (work/"direct.v").write_text(raw)
            tests["direct"] = simulate(work, "direct.v", **options, expected=(12, 13))
            result["mapped"] = synth(work, target, candidate, site)
            tests["mapped"] = simulate(work, "mapped.v", **options)
        if keep:
            keep.mkdir()
            for name in ("bound.v", "direct.v", "mapped.v", "original.v"):
                if (work/name).exists():
                    (keep/name).write_bytes((work/name).read_bytes())
            (keep/"lock.json").write_text(json.dumps(target.lock(), indent=2)+"\n")
        return result, hit
