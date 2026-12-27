"""Compile only the top file. Inspect the imported source graph and both hardware stages."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..baselines.runner import DIRECT, FORMATS, check_fault, hardware
from ..rtl_map.audit import require, token
from ..stage5.runner import edit
from ..stage6a.oracle import _check, _samples, vectors_text
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7d.measure import digest
from ..stage8a.tracking import _locations
from ..syntax.verify_rtl import ROOT
from .cases import COMPONENTS, EXAMPLES, FAULTS, MODULES, TRIAL, meter, panel, widen


def files():
    return {TRIAL, *MODULES.values(), *(p.relative_to(ROOT) for p in (ROOT / EXAMPLES).glob("*.xdl")),
            *(p.relative_to(ROOT) for p in (ROOT / EXAMPLES).glob("*.jsonl"))}


def install(work):
    for path in files():
        target = work / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / path).read_bytes())


def inventory(binary):
    """Compare exact paths, ownership, exports and content hashes for each entry."""
    declarations = {TRIAL: "Trial", EXAMPLES / "alerts.xdl": "Alerts",
                    EXAMPLES / "samples.xdl": "Samples"}
    owners = {path: name.split("$$")[0] for name, path in MODULES.items()}
    private = {MODULES["Alerts$$Flags"], MODULES["Samples$$Clip"]}
    trial = {TRIAL, *(MODULES["Trial$$" + name] for name in COMPONENTS)}
    checks = {TRIAL: trial}
    for case in (widen(), panel(4), meter(10, 8)):
        checks[case.path] = case.declarations | case.sources | trial
    counts = {}
    with TemporaryDirectory(prefix="xdl-import-files-") as tmp:
        work = Path(tmp)
        install(work)
        for entry, paths in checks.items():
            expected = []
            for path in sorted(paths, key=str):
                library = path in declarations
                expected.append(dict(path=str(path), name=declarations.get(path, path.stem),
                                     library=declarations.get(path, owners.get(path)),
                                     kind="library" if library else "module", public=path not in private,
                                     sha256=digest(work / path)))
            raw = success(invoke(work, [binary, str(entry)], "--emit", "sources"))
            require(json.loads(raw) == dict(format="xdl-sources-v1", files=expected),
                    f"{entry} source inventory mismatch: {raw}")
            counts[str(entry)] = len(expected)
    return counts


def command(binary, case):
    cmd = [binary, str(case.path)]
    for key, value in case.params.items():
        cmd.extend(("-P", f"{key}={value}"))
    return cmd


def paths(case):
    result = {}
    todo = [(case.name, case.name)]
    while todo:
        name, symbol = todo.pop()
        result[name] = symbol
        todo.extend((name + "." + child, kind) for child, kind in case.graph[symbol].items())
    return result


def check_map(work, cmd, case, outputs):
    """Read source ranges and emitted names back, including the two Channel files."""
    mapping = json.loads(success(invoke(work, cmd, "--emit", "netmap")))
    check_hierarchy(mapping["definitions"], case.graph)
    require(mapping["paths"] == paths(case), "lost or merged instances")
    sources = case.sources | case.declarations | {TRIAL.parent / "trial" / f"{c}.xdl" for c in COMPONENTS}
    require(mapping["sources"] == {str(p): digest(work / p) for p in sources},
            f"incomplete dependencies: {sorted(mapping['sources'])}")
    rtl = {k: outputs[k].encode().splitlines() for k in ("sv", "v")}
    locations = {k: 0 for k in rtl}
    for symbol, item in mapping["definitions"].items():
        module = symbol.split("$W$")[0]
        params = symbol[len(module):].split("$")[1:]
        source = case.path if symbol == case.name else MODULES[module]
        src = (work / source).read_bytes().splitlines()
        local = module.split("$$")[-1]
        require(item["source"] == str(source) and token(src, item["at"]).decode() == local, symbol)
        expected = {k: int(v) for k, v in zip(params[::2], params[1::2], strict=True)}
        require(item["parameters"] == (expected or case.params), f"{symbol} parameters")
        records = [(symbol, item)]
        for name, call in item.get("instances", {}).items():
            require(token(src, call["source"]).decode() == name, f"{symbol}.{name} call")
            records.append((name, call))
        for name, signal in item["signals"].items():
            require(token(src, signal["source"]).decode() == name.split(".")[0], f"{symbol}.{name}")
            records.append((name.replace(".", "$"), signal))
        for name, record in records:
            for target, lines in rtl.items():
                word = token(lines, record[target]).decode()
                require(word in (name, "\\" + name + " "), f"{target} expected {name}, got {word}")
                locations[target] += 1
    for target in DIRECT:
        locations[target] = _locations(work, mapping, outputs[target], target, False)
    (work / "mapping.json").write_text(json.dumps(mapping))
    options = ["--verify-map", "mapping.json"]
    for target, text in outputs.items():
        (work / target).write_text(text)
        options.extend(("--verify-" + target, target))
    checked = json.loads(success(invoke(work, cmd, *options)))
    require(checked["ok"] and set(checked["verified"]) == {"map", *FORMATS}, "incomplete verification")
    return dict(paths=mapping["paths"], sources=mapping["sources"], locations=locations)


def trial(binary, orc, quick, case, mutated):
    with TemporaryDirectory(prefix="xdl-import-") as tmp:
        work = Path(tmp)
        install(work)
        cmd = command(binary, case)
        fault = None
        if mutated:
            file, old, new, fault = FAULTS[case.name]
            path = work / file
            path.write_text(edit(path.read_text(), old, new))
        (work / "vectors.jsonl").write_text(vectors_text(case.design))
        results = dict(vectors=digest(work / "vectors.jsonl"), samples=len(case.design.vectors),
                       first_difference=fault, state_bits=case.bits, hardware={}, engines={})
        for engine, program in (("interpreter", binary), ("orc", orc)):
            if not program:
                continue
            args = [program, *cmd[1:]]
            if fault:
                proc = invoke(work, args, "--sim", "vectors.jsonl", "--engine", engine)
                check_fault(proc, args, case.design, fault)
            else:
                lines = success(invoke(work, args, "--sim", "vectors.jsonl", "--engine", engine)).splitlines()
                length = len(case.design.vectors)
                require(len(lines) == length + 1, "incomplete replay")
                _samples(case.design, lines[:-1])
                _check(lines[-1], dict(engine=engine, status="ok", samples=length, checked=length),
                       f"{case.key} completion")
            results["engines"][engine] = "detected" if fault else "passed"
        outputs = {t: success(invoke(work, cmd, "--emit", t)) for t in FORMATS}
        results.update(check_map(work, cmd, case, outputs))
        if not quick:
            spec = SimpleNamespace(GRAPH=case.graph)
            for target, text in outputs.items():
                stats = hardware(work, spec, case.design, target, text, fault, case.bits)
                if not fault:
                    require(stats["flops"] == case.bits, f"{target} unexpected state {stats}")
                results["hardware"][target] = stats
        return results


def smoke(binary):
    """Run the README commands with defaults and no options other than --sim."""
    with TemporaryDirectory(prefix="xdl-import-smoke-") as tmp:
        work = Path(tmp)
        install(work)
        entries = {}
        for name, length in (("Widen", 4), ("AlarmPanel", 8), ("AudioMeter", 10)):
            arg = str(EXAMPLES / (name + ".xdl"))
            cmd = [binary, arg]
            rtl = success(invoke(work, cmd))
            require(rtl == success(invoke(work, cmd, "--emit", "sv")), "different default RTL")
            result = success(invoke(work, cmd, "--sim", str(EXAMPLES / (name + ".jsonl"))))
            lines = result.splitlines()
            require(len(lines) == length + 1 and json.loads(lines[-1]) ==
                    dict(checked=length, engine="interpreter", samples=length, status="ok"),
                    f"{name} incomplete example")
            inner = success(invoke(work / EXAMPLES, [binary, name + ".xdl"], "--sim", name + ".jsonl"))
            require(inner == result, f"{name} working directory changed observations")
            entries[name] = length
        return entries


def negatives(binary):
    """Reject private access and missing file-local imports even with other paths to Trial."""
    tests = [
        ("private", "AlarmPanel", EXAMPLES / "AlarmPanel.xdl",
         "inst supply = Alerts.Channel[W = W](clk = clk, rst = rst,\n"
         "            raised = power, ack = ack_power)",
         "inst supply = Alerts.Flags[W = W](clk = clk, rst = rst, updated = power)",
         "E_VISIBILITY", ("Alerts", "Flags")),
        ("missing", "AudioMeter", MODULES["Alerts$$Channel"],
         'import Trial from "../../../stdlib/trial.xdl"', "",
         "E_IMPORT", ("Trial",)),
    ]
    results = {}
    for label, name, file, old, new, expected, details in tests:
        with TemporaryDirectory(prefix="xdl-import-bad-") as tmp:
            work = Path(tmp)
            install(work)
            path = work / file
            path.write_text(edit(path.read_text(), old, new))
            result = invoke(work, [binary, str(EXAMPLES / (name + ".xdl"))])
            require(result.returncode == 1 and not result.stdout and
                    all(s in result.stderr for s in (str(file), expected + ":", *details)),
                    f"{label} expected {expected}, got {result.stderr}")
            results[label] = result.stderr.strip()
    return results


def relocation(binary):
    """A move must invalidate navigation while preserving source-free hardware."""
    with TemporaryDirectory(prefix="xdl-import-move-") as tmp:
        work = Path(tmp)
        install(work)
        case = panel(4)
        cmd = [binary, str(case.path)]

        def plain():
            return {t: success(invoke(work, cmd, "--emit", t, "--no-source-comments")) for t in FORMATS}

        original = plain()
        baseline = success(invoke(work, cmd, "--emit", "netmap"))
        (work / "old.json").write_text(baseline)
        src = MODULES["Alerts$$Flags"]
        dst = EXAMPLES / "alerts/Flags.xdl"
        declaration = work / EXAMPLES / "alerts.xdl"
        text = declaration.read_text()
        (work / src).rename(work / dst)
        declaration.write_text(edit(text, str(src.relative_to(EXAMPLES)), str(dst.relative_to(EXAMPLES))))
        failed = invoke(work, cmd, "--verify-map", "old.json")
        require(failed.returncode == 1 and not failed.stdout and "E_STALE_MAP:" in failed.stderr
                and str(dst) in failed.stderr, f"stale location accepted: {failed.stderr}")
        moved = json.loads(success(invoke(work, cmd, "--emit", "netmap")))
        body = moved["definitions"]["Alerts$$Flags$W$4"]
        require(body["source"] == str(dst) and str(src) not in moved["sources"]
                and moved["sources"][str(dst)] == digest(work / dst), "stale private definition")
        require(plain() == original, "moving a private module changed the circuit")
        (work / dst).rename(work / src)
        declaration.write_text(text)
        require(baseline == success(invoke(work, cmd, "--emit", "netmap")), "failed to restore map")
        return dict(from_file=str(src), to_file=str(dst), stale=failed.stderr.strip(),
                    unchanged=list(FORMATS))
