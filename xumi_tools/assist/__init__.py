"""Machine-readable semantic queries and bounded differential replay for Xumi."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.trace import Graph

from .events import EventGraph, bit_changes


class Diagnostic(ValueError):
    def __init__(self, diagnostic):
        self.detail = diagnostic
        super().__init__(diagnostic["message"])


def unique(entries):
    result = {}
    for key, value in entries:
        if key in result:
            raise ValueError(f"duplicate key {key}")
        result[key] = value
    return result


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def session(compiler, requests):
    data = "".join(json.dumps(request)+"\n" for request in requests)
    p = subprocess.run([compiler, "--session-v1"], input=data, capture_output=True,
                       text=True, timeout=60)
    if p.stderr or p.returncode not in (0, 1):
        raise ValueError(f"compiler exited {p.returncode}: {p.stderr[:500]}")
    replies = [json.loads(line, object_pairs_hook=unique) for line in p.stdout.splitlines()]
    if (len(replies) != len(requests) or any(r["version"] != 1 for r in replies)
            or bool(p.returncode) != any(not r["ok"] for r in replies)):
        raise ValueError("invalid V1 session response")
    return replies


def source_graph(compiler, request):
    args = [compiler, request["top"]]
    for lib in request["libs"]:
        args.extend(["--lib", lib])
    for key, path in request.get("libraries", {}).items():
        args.extend(["--library", f"{key}={path}"])
    p = subprocess.run([*args, "--emit", "sources"], capture_output=True, text=True, timeout=30)
    if p.returncode:
        reply, = session(compiler, [request])
        if not reply["ok"]:
            raise Diagnostic(reply["diagnostic"])
        raise ValueError(p.stderr[:500])
    data = json.loads(p.stdout, object_pairs_hook=unique)
    if data["format"] != "xumi-sources-v1":
        raise ValueError("unknown source manifest")
    files = {item["path"]: item for item in data["files"]}
    for entry in data.get("bindings", []):
        if (entry["source"] not in files or entry["library"] != files[entry["path"]]["library"]
                or not entry["local"] or entry["line"] < 1 or entry["column"] < 1):
            raise ValueError("unresolved logical binding")
        if entry.get("key") and (Path(request["libraries"][entry["key"]]).resolve()
                                 != Path(entry["path"]).resolve()):
            raise ValueError("different library key resolution")
    return data


def definitions(ir):
    return ir["definitions"] if "definitions" in ir else {ir["module"]: ir}


def lookup(graph, ir, sources, path, **query):
    up = graph.trace(path, **query)
    down = graph.trace(path, direction="downstream", **query)
    path = up["query"]["path"]
    info = graph.info[path]
    unit = definitions(ir)[info["definition"]]
    source = next(f for f in sources["files"] if f["path"] == unit["source"])
    peers = sorted(k for k, s in graph.info.items()
                   if s["declaration"] == info["declaration"] and k != path)
    instances = path.rsplit(".", 1)[0].split(".")
    files = [definitions(ir)[graph.top]["source"]]
    imports = []
    scope = definitions(ir)[graph.top]
    for alias in instances[1:]:
        scope = definitions(ir)[scope["instances"][alias]["definition"]]
        library = next(f["library"] for f in sources["files"] if f["path"] == scope["source"])
        imports.extend(b for b in sources.get("bindings", ())
                       if b["source"] == files[-1] and b["library"] == library)
        files.append(scope["source"])
    outputs = [r for r in down["rows"] if r["role"] == "output" and r["path"].count(".") == 1]
    return dict(path=path, symbol=info, parameters=unit["parameters"], source=source,
                instance_sources=files, matching_imports=imports, other_instances=peers,
                upstream=up, downstream=down, possible_outputs=[
                    {k: r[k] for k in ("path", "bits", "sample", "phase")} for r in outputs])


def expression_lines(ir, row):
    """Report the complete expression span separately from the selected output bits."""
    driver = row["driver"]
    if driver["kind"] not in ("next", "bind", "drive"):
        return [driver["line"]]
    unit = definitions(ir)[row["definition"]]
    pin = row["path"].rsplit(".", 1)[-1]
    pending = [unit["signals"][pin][driver["kind"]]]
    seen, lines = set(), set()
    while pending:
        index = pending.pop()
        if index not in seen:
            seen.add(index)
            node = unit["nodes"][index]
            lines.add(node["at"]["line"])
            pending.extend(node["args"])
    return sorted(lines)


def differences(rows, reply, checked, *, events=False):
    """Index mismatches by observed sample, phase and pin, including simultaneous ones."""
    trace = reply["trace"]
    index = "event" if events else "sample"
    completion = {"status": "ok", "engine": "interpreter", index+"s": len(rows), "checked": 0}
    if len(trace) != len(rows)+1 or trace[-1] != completion:
        raise ValueError("invalid unchecked replay completion")
    errors = {}
    checks = unknown = 0
    fields = [("after", "expect")] if events else [("before", "before"), ("after", "expect")]
    for n, (row, sample) in enumerate(zip(rows, trace[:-1], strict=True), 1):
        if sample[index] != n:
            raise ValueError("out-of-order sample")
        for phase, field in fields:
            for pin, expected in row.get(field, {}).items():
                actual = sample[phase][pin]
                if any(type(v) is not int and not (events and v is None) for v in (actual, expected)):
                    raise ValueError("expected an integer or an event null")
                projected = None in (expected, actual)
                checks += 1
                unknown += projected
                if actual != expected:
                    errors[n, phase, pin] = dict(sample=n, phase=phase, signal=pin,
                                                expected=expected, actual=actual, bits=None if projected else hex(expected ^ actual))
    if not checks:
        raise ValueError("no expected observations")
    if checked["ok"]:
        if errors or checked["trace"][:-1] != trace[:-1]:
            raise ValueError("checked and unchecked results differ")
        first = None
    else:
        diag = checked["diagnostic"]
        if diag["code"] != "E_MISMATCH":
            raise Diagnostic(diag)
        event = diag["event"]
        key = event["index"], event["phase"], event["signal"]
        if (event["kind"] != index or key not in errors or next(iter(errors))[:2] != key[:2]
                or any(errors[key][k] != event[k] for k in ("expected", "actual"))
                or checked["trace"] != trace[:event["index"]-1]):
            raise ValueError("V1 first difference or prefix does not match full replay")
        first = errors.pop(key)
        errors = {key: first, **errors}
    summary = dict(samples=len(rows), observations=checks, differences=len(errors), first=first,
                   by_pin=dict(Counter(key[2] for key in errors)))
    if events:
        summary.update(mode="events", projected_unknown=unknown, first_event_differences=[
            error for (number, _, _), error in errors.items() if first and number == first["sample"]])
    return summary, errors


def explain(graph, ir, errors, witnesses, history, limit):
    # Prioritize different pins and phases before allocating more traces to one bus.
    distinct, groups = {}, {}
    for item in errors.values():
        key = item["phase"], item["signal"]
        distinct.setdefault(key, item)
        groups.setdefault((*key, item["bits"]), item)
    cases = [*distinct.values(), *(v for v in groups.values()
                                   if v is not distinct[v["phase"], v["signal"]])]
    candidates = {}
    examples = []
    for i, item in enumerate(cases[:witnesses]):
        r = graph.trace(item["signal"], item["sample"], item["phase"], expected=item["expected"],
                        actual=item["actual"], limit=limit, history=history)
        examples.append(dict(**item, stops=r["stopped"], rows=len(r["rows"])))
        if isinstance(graph, EventGraph):
            examples[-1]["active"] = r["active"]
        for row in r["rows"]:
            d = row.get("driver")
            if not d:
                continue
            path = row["path"]
            if path not in candidates:
                candidates[path] = dict(driver=d, expression_lines=expression_lines(ir, row),
                                        witness_bits={})
            if "driver_event" in row:
                times = candidates[path].setdefault("driver_events", {}).setdefault(str(i), [])
                if row["driver_event"] not in times:
                    times.append(row["driver_event"])
            bits = candidates[path]["witness_bits"]
            bits[str(i)] = hex(int(bits.get(str(i), "0"), 16) | int(row["bits"], 16))
    return dict(witnesses=examples, omitted_groups=len(cases)-len(examples), possible_drivers=candidates)


def compare(old, new):
    def group(keys, observations):
        first = next((row for key, row in observations.items() if key in keys), None)
        return dict(count=len(keys), first=first)

    overlap = old.keys() & new.keys()
    return dict(resolved=group(old.keys()-new.keys(), old), introduced=group(new.keys()-old.keys(), new),
                remaining=group(overlap, new), changed_but_wrong=sum(old[k] != new[k] for k in overlap))


def capture_bundle(compiler, reply, path):
    if reply["ok"]:
        return False
    with TemporaryDirectory() as tmp:
        bundle = Path(tmp)/"bundle.json"
        bundle.write_text(json.dumps(reply["bundle"])+"\n")
        p = subprocess.run([compiler, "--replay-bundle", bundle], cwd=tmp, text=True,
                           capture_output=True, timeout=60)
        if p.returncode or json.loads(p.stdout)["diagnostic"] != reply["diagnostic"]:
            raise ValueError("bundle failed to reproduce the exact diagnostic")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as output:
            output.write(bundle.read_bytes())
    return True


def assess(compiler, top, *, libs=(), libraries=None, params=None, sim=None, events=None,
           baseline=None, replace=None,
           capture=None, path=None, sample=1, phase="after", bit=None, limit=192, history=1, witnesses=12):
    if sim and events:
        raise ValueError("choose --sim or --events")
    stimulus = sim or events
    if not (path or stimulus) or ((replace or capture) and not stimulus):
        raise ValueError("provide a path or simulation, replacements and capture need a stimulus")
    if not path and (bit is not None or sample != 1 or phase != "after"):
        raise ValueError("bit, sample and phase specify a path query")
    if not (1 <= witnesses <= 32 and 1 <= limit <= 4096 and 0 <= history <= 32):
        raise ValueError("expected witnesses 1..32, limit 1..4096 and history 0..32")
    compiler = Path(compiler).resolve(strict=True)
    package_files = {}
    project = None
    if Path(top).suffix == ".toml":
        from xumi_tools.project import check_boundaries, resolve
        if libs or libraries or params:
            raise ValueError("use the manifest's own library and parameter bindings")
        project = resolve(Path(top), compiler=compiler)
        if project.dependencies or project.lockfile.exists():
            project.verify_lock()
            package_files[project.lockfile] = digest(project.lockfile)
        for unit in project.units().values():
            package_files.update({p: digest(p) for p in unit.files()})
        top, libs, libraries, params = project.source, project.libs, project.libraries, project.params
    request = dict(version=1, top=str(top), libs=list(map(str, libs)), params=params or {})
    if libraries:
        request["libraries"] = {key: str(file) for key, file in libraries.items()}
    if project and project.images:
        request["images"] = {key: str(file) for key, file in project.images.items()}
    inventory = source_graph(compiler, request)
    report = dict(format="xumi-assist-v1", compiler=digest(compiler), sources=inventory)
    if project and project.images:
        report["images"] = {key: dict(path=project.relative(file), sha256=package_files[file])
                            for key, file in project.images.items()}
    files = {Path(f["path"]).resolve(): f["sha256"] for f in inventory["files"]}
    mode = "events" if events else "sim"
    context = dict(request=request, mode=mode, sources=inventory, compiler=report["compiler"],
                   package={str(path): value for path, value in package_files.items()},
                   stimulus=digest(stimulus) if stimulus else None, cwd=os.getcwd())
    report["snapshot"] = sha256(json.dumps(context, sort_keys=True).encode()).hexdigest()
    if baseline:
        previous = json.loads(Path(baseline).read_text(), object_pairs_hook=unique)
        if not isinstance(previous, dict) or previous.get("snapshot") != report["snapshot"]:
            raise Diagnostic(dict(code="E_STALE", message="previous report has different build or replay inputs"))
    overlays = {str(Path(k).resolve()): Path(v).read_text() for k, v in (replace or {}).items()}
    if len(overlays) != len(replace or {}) or any(Path(p) not in files for p in overlays):
        raise ValueError("each overlay must refer to a different project source")
    for source, value in package_files.items():
        if source in files and files[source] != value:
            raise Diagnostic(dict(code="E_STALE", message=f"input changed during resolution: {source}"))
    files.update(package_files)
    with TemporaryDirectory() as tmp:
        emit = ["ir", "sources"]
        build = request | dict(emit=emit)
        requests = []
        if stimulus:
            files[Path(stimulus).resolve()] = context["stimulus"]
            rows = [json.loads(line, object_pairs_hook=unique) for line in Path(stimulus).read_text().splitlines()]
            if not rows or len(rows) > 100000:
                raise ValueError("expected 1..100000 samples")
            data = Path(tmp)/"inputs.jsonl"
            data.write_text("".join(json.dumps(dict(inputs=r["inputs"]))+"\n" for r in rows))
            build[mode] = str(data)
            checked = request | {mode: str(stimulus)}
            requests.append(checked | dict(capture=bool(capture)))
        requests.append(build)
        if overlays:
            requests.extend([checked | dict(overlays=overlays), build | dict(overlays=overlays)])
        replies = session(compiler, requests)
    if report["compiler"] != digest(compiler) or any(digest(p) != sha for p, sha in files.items()):
        raise ValueError("compiler, sources or stimulus changed during replay")
    for reply in replies:
        if not reply["ok"] and reply["diagnostic"]["code"] != "E_MISMATCH":
            raise Diagnostic(reply["diagnostic"])
    build = replies[int(bool(stimulus))]
    if build["artifacts"]["sources"] != inventory:
        raise ValueError("CLI and session source inventories disagree")
    ir = build["artifacts"]["ir"]
    if project:
        check_boundaries(project, ir)
    graph = EventGraph(ir, rows) if events else Graph(ir)
    if path and events:
        report["query"] = graph.trace(path, sample, phase, bit=bit, limit=limit, history=history)
    elif path:
        report["query"] = lookup(graph, ir, inventory, path, sample=sample, phase=phase,
                                 bit=bit, limit=limit, history=history)
    if stimulus:
        summary, old = differences(rows, build, replies[0], events=bool(events))
        report["simulation"] = summary | explain(graph, ir, old, witnesses, history, limit)
        report["stimulus"] = context["stimulus"]
        if old:
            report["diagnostic"] = replies[0]["diagnostic"]
        if overlays:
            summary, new = differences(rows, replies[-1], replies[-2], events=bool(events))
            actual = {Path(f["path"]).resolve(): f["sha256"]
                      for f in replies[-1]["artifacts"]["sources"]["files"]}
            changes = {k: sha256(v.encode()).hexdigest() for k, v in overlays.items()}
            planned = {Path(f["path"]).resolve(): f["sha256"] for f in inventory["files"]}
            planned.update({Path(k): v for k, v in changes.items()})
            if actual != planned:
                raise Diagnostic(dict(code="E_STALE", message="replacement changed the source inventory"))
            new_ir = replies[-1]["artifacts"]["ir"]
            if project:
                check_boundaries(project, new_ir)
            new_graph = EventGraph(new_ir, rows) if events else Graph(new_ir)
            report["candidate"] = summary | compare(old, new) | explain(
                new_graph, new_ir, new, witnesses, history, limit)
            report["candidate"]["bits"] = bit_changes(old, new)
            report["candidate"]["resolved_witnesses"] = [
                i for i, item in enumerate(report["simulation"]["witnesses"])
                if (item["sample"], item["phase"], item["signal"]) not in new]
            report["candidate"]["overlays"] = changes
        if capture:
            report["reproduced"] = capture_bundle(compiler, replies[0], capture)
    return report
