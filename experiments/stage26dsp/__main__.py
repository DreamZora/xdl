"""Two unchanged public traces through the old sources and the shared numeric library."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from xumi_tools.project import ProjectError, build, resolve
from xumi_tools.project.manifest import library_flags
from ..legacy_release import ROOT as V1
from ..stage5.runner import edit
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7d.measure import digest, version
from ..stage8b.hardware.runner import TARGETS
from ..stage8b.simulation.runner import events
from ..stage8b.simulation.trace import implicit, samples
from .cases import HERE, ROOT, corpus, edits, fault_edit, graph
from .hardware import hardware


def equal(a, b, where):
    if a != b:
        raise ValueError(f"{where}: {str(a)[:250]} != {str(b)[:250]}")


def fingerprint(text):
    return sha256(text.encode()).hexdigest()


def interface(signature):
    return {k: {n: {a: v for a, v in s.items() if a != "at"} for n, s in signature[k].items()}
            for k in ("inputs", "outputs", "domains")}


def rejects(work, cmd, libraries):
    errors = {}
    top = work / cmd[1]
    old, new, required = (("13, N", "12, N", "expected Uint(12), got Uint(13)")
                          if top.stem == "Fir5" else
                          ("inst nw = Num.XExtend[W = 8, E = 3", "inst nw = Num.XExtend[W = 8, E = 2",
                           "expected Uint(10), got Uint(11)"))

    def reject(command, code, detail):
        result = invoke(work, command, "--emit", "ir")
        if (result.returncode != 1 or result.stdout or code not in result.stderr
                or detail not in result.stderr or not result.stderr.startswith(top.name + ":")):
            raise ValueError(f"expected {code} {detail}, got {result.stderr}")
        errors[code] = result.stderr.strip()

    rest = {k: v for k, v in libraries.items() if k != "std.numeric"}
    reject(cmd[:2] + library_flags(rest), "E_IMPORT", "std.numeric")
    original = top.read_text()
    top.write_text(edit(original, old, new))
    reject(cmd, "E_TYPE", required)
    top.write_text(original)
    return errors


def replay(work, cmd, data, migrated, fault=None):
    def emit(kind):
        return json.loads(success(invoke(work, cmd, "--emit", kind)))

    widths = data.case.ports[1]
    expected = data.faults[fault][3] if fault else None
    output = events(work, cmd, data.rows, widths, expected=expected)
    result = dict(events=fingerprint(output))
    if fault:
        result["first"] = expected
        if not migrated:
            return result
    else:
        (work / "trace.jsonl").write_text(samples(data.rows))
        out = success(invoke(work, cmd, "--sim", "trace.jsonl"))
        implicit(data.rows, widths, out)
        result.update(sim=fingerprint(out), signature=interface(emit("signature")))

    meta = emit("netmap")
    hierarchy = graph(data.name, migrated)
    check_hierarchy(meta["definitions"], hierarchy)
    top = data.case.top
    paths = {top: top, **{f"{top}.{key}": value for key, value in hierarchy[top].items()}}
    equal(meta["paths"], paths, "active paths")
    sources = {p: digest(work / p) for p in meta["sources"]}
    equal(meta["sources"], sources, "input identity")
    if not fault:
        ir = emit("ir")["definitions"]
        check_hierarchy(ir, hierarchy)
        bits = sum(s["width"] for node in paths.values() for s in ir[node]["signals"].values()
                   if s["role"] == "register")
        equal(bits, 52 if data.name == "fir" else 150, "register bits")
        result.update(sources=sources, paths=paths, register_bits=bits)
    result["hardware"] = {t: hardware(work, cmd, data, hierarchy, t, meta, fault) for t in TARGETS}
    return result


def exercise(data, compiler, migrated, tmp):
    if migrated:
        # Preserve manifest-relative paths and the original dependency closure.
        work = tmp / HERE.relative_to(ROOT) / data.name
        shutil.copytree(HERE / data.name, work)
        shutil.copytree(V1 / "stdlib", tmp / "stdlib")
        shutil.copytree(V1 / "examples", tmp / "examples")
        manifest = work / "xumi.toml"
        unit = resolve(manifest, compiler=compiler)
        libraries = unit.library_paths()
        cmd = [compiler, unit.source.name, *library_flags(libraries)]
        cold = build(manifest, compiler, write_lock=True, cache=tmp / "cache")
        errors = rejects(work, cmd, libraries)
    else:
        work = tmp
        cmd = [compiler]
        for src in data.sources:
            dst = work / Path(src).name
            dst.write_bytes((ROOT / src).read_bytes())
            cmd.extend([dst.name] if len(cmd) == 1 else ["--lib", dst.name])

    result = replay(work, cmd, data, migrated)
    if migrated:
        equal(set(result["sources"]), {unit.relative(p) for p in unit.imports} | {unit.source.name},
              "workspace source inventory")
        for target in ("sv", "v"):
            equal(result["hardware"][target]["sha256"], fingerprint(cold.artifacts[target]),
                  "manifest and compiler output")
        result.update(errors=errors, libraries=libraries, lock=digest(work / "xumi.lock"),
                      manifest=digest(manifest), edits=edits(data))
    else:
        equal(set(result["sources"]), {Path(p).name for p in data.sources}, "legacy source inventory")
    result["faults"] = {}
    for key in data.faults:
        src, before, after, _ = fault_edit(data, key, migrated)
        files = [work / p for p in result["sources"] if Path(p).name == src]
        path, = files
        original = path.read_text()
        path.write_text(edit(original, before, after))
        stale = migrated and path.parent != work
        if stale:
            try:
                build(manifest, compiler, locked=True, cache=tmp / "cache")
            except ProjectError as err:
                equal(err.code, "E_LOCK", "modified library")
            else:
                raise ValueError("cache accepted a stale library")
        record = replay(work, cmd, data, migrated, key)
        if stale:
            record["stale_lock"] = "E_LOCK"
        record.update(file=str(path.relative_to(work)), line=original[:original.index(before)].count("\n")+1,
                      source_sha256=digest(path))
        result["faults"][key] = record
        path.write_text(original)
    if migrated:
        restored = build(manifest, compiler, locked=True, cache=tmp / "cache")
        equal(restored.artifacts, cold.artifacts, "restore")
        state = restored.report["units"][unit.name]["state"]
        equal(state, "reused", "restored cache")
        result["restored"] = state
        for t in TARGETS:
            equal(fingerprint(success(invoke(work, cmd, "--emit", t))),
                  result["hardware"][t]["sha256"], f"restored {t}")
    return result


def run_case(name, baseline, compiler, workers):
    data = corpus(name)
    results = {"corpus": data.details}

    def execute(item):
        label, binary = item
        with TemporaryDirectory(prefix="xumi-dsp-") as tmp:
            return label, exercise(data, binary, label == "migrated", Path(tmp))

    groups = (("baseline", baseline), ("original", compiler), ("migrated", compiler))
    for label, result in workers.map(execute, groups):
        results[label] = result
        for field in ("events", "sim", "signature", "register_bits"):
            equal(result[field], results["baseline"][field], f"{name}/{label}/{field}")
        if label == "original":
            equal(result, results["baseline"], "unchanged original design")
        print(name, label, data.details["samples"], len(result["faults"]), "faults", flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--jobs", type=int, choices=(1, 2, 3), default=1)
    args = parser.parse_args()
    old, new = (p.resolve(strict=True) for p in (args.baseline, args.compiler))
    report = dict(baseline=digest(old), compiler=digest(new), yosys=version("yosys", "-V"),
                  iverilog=version("iverilog", "-V"))
    with ThreadPoolExecutor(max_workers=args.jobs) as workers:
        for name in ("fir", "video"):
            report[name] = run_case(name, old, new, workers)
    equal([digest(old), digest(new)], [report["baseline"], report["compiler"]], "compiler changed")
    if args.json:
        if args.json.resolve() in (old, new):
            parser.error("cannot overwrite compiler")
        args.json.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
