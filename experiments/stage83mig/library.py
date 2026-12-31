"""Full 75 and 80 checks, with the F47 observations for 13 and 22."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
import json
import subprocess
import sys

from experiments.legacy_release import ROOT as V1
from xumi_tools.coverage import require
from xumi_tools.project import digest, encoded
from ..stage75 import check_catalog, contracts, fingerprint, recheck, stored
from ..stage75.__main__ import TASKS, kit, tools
from ..stage80extend.__main__ import run as extend
from . import HERE, MEMBER, RC2, ROOT, old_and_new, read

UPDATED = {"stage13": "after13.json", "stage22": "after22.json"}
WIDTH = ("stage80extend", "stage80narrow", "stage80narrow/locks", "stage80narrow/hold")


def replay(suite, out, programs, stamps, jobs):
    if suite not in UPDATED:
        return recheck.replay(suite, out, programs, stamps, jobs, RC2)
    path = out / (suite + ".json")
    args = [sys.executable, "-m", "experiments." + suite, "--compiler", programs["compiler"],
            "--orc", programs["orc"], "--json", path]
    with (out / (suite + ".log")).open("x") as stream:
        subprocess.run(args, cwd=ROOT, check=True, timeout=2400, stdout=stream, stderr=subprocess.STDOUT)
    return verify(suite, path, stamps)


def verify(suite, path, stamps):
    if suite not in UPDATED:
        return recheck.verify(suite, read(path), stamps, RC2)
    reference = HERE.parent / "stage78mask" / UPDATED[suite]
    expected = read(reference)
    expected["tools"].update(version=f"xdl {RC2}", compiler=stamps["compiler"], orc=stamps["orc"])
    require(read(path) == expected, f"{suite} diverged from F47")
    return dict(reference=digest(reference), rows=len(expected["cases"]))


def legacy_slot():
    return stored.SLOT.replace("import std.flow", "import old.trial as Old").replace("flow.", "Old.")


def stored_reference(prior):
    """The old Trial index includes XMaskMerge even when only XStored is instantiated."""
    root = V1 / "stdlib"
    sources = {str(p.relative_to(root)): digest(p) for p in (root / "trial").glob("*.xdl")}
    sources["trial.xdl"] = digest(root / "trial.xdl")
    sources["Slot.xdl"] = sha256(legacy_slot().encode()).hexdigest()
    before, after = old_and_new()
    result = deepcopy(prior["stored"])
    legacy = result["minimum"]["legacy"]
    key = "trial/XMaskMerge.xdl"
    require(sources[key] == after and legacy["sources"] == fingerprint(sources | {key: before}),
            "changed legacy XStored reference")
    legacy["sources"] = fingerprint(sources)
    return result


def full(programs, out, jobs, *, retained=None):
    out.mkdir()
    stamps = tools(programs)
    prior = read(HERE.parent / "stage75/results.json")
    compiler = programs["compiler"]
    headers = contracts()
    old = headers | {MEMBER: ("stage13", old_and_new()[0])}
    require(fingerprint(old) == prior["public"]["headers"], "different catalog")
    for name, exe in programs.items():
        root = compiler.parent if name == "orc" else exe.parent
        require(check_catalog(exe, root) == prior["public"]["signatures"], "changed public signatures")
    public = dict(kit=kit(compiler), headers=fingerprint(headers), signatures=prior["public"]["signatures"])
    output = subprocess.check_output([compiler, "examples/std/StoredFifo.xdl", "--library-root", "stdlib",
                                      "--sim", "examples/std/StoredFifo.jsonl"], cwd=compiler.parent, timeout=15)
    rows = output.splitlines()
    require(len(rows) == 11 and json.loads(rows[-1]) == read(HERE.parent / "stage75/rc.json")["example"],
            "changed example")
    cases = {} if retained is None else {
        name: verify(name, retained[name], stamps) for name in recheck.ALL
    }
    with ThreadPoolExecutor(jobs) as pool:
        calls = {suite: pool.submit(replay, suite, out, programs, stamps, jobs)
                 for suite in sorted(recheck.ALL, key=lambda name: name != "stage46h") if suite not in cases}
        calls.update({task.__name__: pool.submit(stored.check, task, programs) for task in TASKS})
        for name, call in calls.items():
            cases[name] = call.result()
    suites = {name: cases.pop(name) for name in recheck.ALL}
    require(fingerprint(cases) == fingerprint(stored_reference(prior)), "changed XStored evidence")
    fft = recheck.fft(compiler, out)
    require(fft == prior["fft"] and stamps == tools(programs), "FFT cost or programs changed")
    result = dict(stored=cases, fft=fft, public=public, suites=suites, programs=stamps)
    (out / "results.json").write_bytes(encoded(result))
    return dict(programs=stamps, **{k: fingerprint(v) for k, v in result.items() if k != "programs"},
                example=json.loads(rows[-1]), report=fingerprint(result))


def reference(name, stamps):
    src = HERE.parent / name / "results.json"
    expected = read(src)
    pair = dict(compiler=stamps["compiler"], orc=stamps["orc"])
    if name == "stage80extend":
        expected.update(**pair, baseline=stamps["baseline"])
    elif name == "stage80narrow":
        expected["tools"].update(pair)
    elif name == "stage80narrow/hold":
        expected["programs"].update(interpreter=pair["compiler"], orc=pair["orc"])
    elif name == "stage80narrow/locks":
        expected.update(compiler=pair["compiler"])
    else:
        raise ValueError(name)
    return dict(reference=digest(src), actual=fingerprint(expected))


def numeric(programs, out):
    out.mkdir()
    stamps = tools(programs)
    compiler, baseline, orc = (programs[k] for k in ("compiler", "baseline", "orc"))
    result = {}
    for name in WIDTH:
        directory = out / name
        path = directory / "results.json"
        if name == "stage80extend":
            directory.mkdir()
            path.write_bytes(encoded(extend(compiler, baseline, orc)))
        else:
            cmd = [sys.executable, "-m", "experiments." + name.replace("/", "."),
                   "--compiler", compiler, "--out", directory]
            cmd += ["--old", baseline] if name.endswith("/locks") else ["--orc", orc]
            subprocess.run(cmd, cwd=ROOT, check=True, timeout=2400)
        check = reference(name, stamps)
        require(fingerprint(read(path)) == check["actual"], f"different {name} evidence")
        result[name] = check
    require(stamps == tools(programs), "changed tools")
    return result


def rows(width):
    for raw in range(1 << width):
        signed = raw if raw < 1 << (width - 1) else raw - (1 << width)
        if width in (8, 16):
            expect = dict(zero_ext=raw, sign_ext=signed % (1 << (width + 3)))
        else:
            limited = max(-128, min(127, signed))
            expect = dict(low_bits=raw % 256, saturated=limited % 256, clipped=int(limited != signed))
        yield dict(inputs=dict(data_in=raw), expect=expect)


def exhaustive(programs, out):
    """Use the installed source directly over every known input at all four promised points."""
    out.mkdir()
    result = {}
    for width in (8, 16, 9, 13):
        name, param = ("XExtend", "E=3") if width in (8, 16) else ("XNarrow", "N=8")
        case = f"{name}-{width}"
        vectors = out / (case + ".jsonl")
        with vectors.open("x") as stream:
            for row in rows(width):
                print(json.dumps(row, sort_keys=True), file=stream)
        tests = 1 << width
        record = dict(inputs=digest(vectors), checked=tests, traces={})
        for key, program in programs.items():
            engine = "orc" if key == "orc" else "interpreter"
            kit = programs["compiler"] if key == "orc" else program
            source = kit.parent / "stdlib/trial" / (name + ".xdl")
            require(digest(source) == digest(V1 / "stdlib/trial" / source.name), "changed arithmetic")
            log = out / f"{case}-{key}.jsonl"
            with log.open("xb") as stream:
                subprocess.run([program, source, "-P", f"W={width}", "-P", param, "--batch-size", "256",
                                "--engine", engine, "--sim", vectors], cwd=out, check=True,
                               stdout=stream, timeout=120)
            with log.open() as stream:
                for index, row in enumerate(rows(width), 1):
                    require(json.loads(stream.readline()) == dict(sample=index, before=None, after=row["expect"]),
                            (case, key, index))
                require(json.loads(stream.readline()) == dict(engine=engine, status="ok", samples=tests,
                                                               checked=tests) and not stream.read(),
                        (case, key, "summary"))
            record["traces"][key] = digest(log)
        require(record["traces"]["baseline"] == record["traces"]["compiler"], "version drift")
        result[case] = record
    return result
