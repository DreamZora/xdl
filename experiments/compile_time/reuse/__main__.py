"""Drive the same timer and decoder through three policies and four ownership models."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import require
from experiments.stage92.delay import Case, word
from experiments.stage92.delay.__main__ import hardware
from experiments.stage92.sharing.__main__ import cold
from experiments.stage93.boundary.__main__ import edits, session
from xumi_tools.project import ProjectError, build, resolve
from . import BOUND, DECODER, POINTS, TIMER, TOP, VARIANTS, caller, changes, stage
from .oracle import mismatches, vectors
from .transfer import isolated, recover, relocate


def check_lock(work, compiler, roots, params, changed):
    # A lock covers the library indices and all their members, not the
    # editable caller or its parameters. Check refusal before publishing.
    manifest = work / "xumi.toml"
    header = (f'version=1\ntop="observer"\nsource="{TOP}"\nlibrary_roots={json.dumps(roots)}\n'
              '[tests]\ncheck="stim.jsonl"\n[params]\n')
    manifest.write_text(header + "".join(f"{key}={v}\n" for key, v in params.items()))
    project = resolve(manifest, compiler=compiler)
    pins = project.lock()
    imported = sorted(str(f.relative_to(work)) for root in roots for f in (work / root).rglob("*.xum"))
    require(sorted(pins["imports"]) == imported, "incomplete library closure")
    previous = project.lockfile.read_bytes() if project.lockfile.exists() else None
    if previous is not None:
        old = json.loads(previous)["imports"]
        actual = sorted(path for path in imported if old[path] != pins["imports"][path])
        require(actual == changed, (actual, changed))
        if changed:
            try:
                project.verify_lock()
            except ProjectError as err:
                require(err.code == "E_LOCK" and err.context["changed"][1] in changed,
                        (err.code, err.context))
            else:
                raise AssertionError("stale lock accepted")
            require(project.lockfile.read_bytes() == previous, "invalidated pins were overwritten")
        else:
            project.verify_lock()
    build(manifest, compiler, write_lock=True)
    project.verify_lock()
    return project.lockfile.read_bytes()


def shape(art, point, kind, params):
    t, a, q = point
    ports = dict(clk=1, rst=1, advance=1, request=1, addr=(a+q).bit_length())
    outs = dict(phase=(t+q).bit_length(), pulse=1, permit=1, final_word=1)
    sig = art["signature"]
    for name, widths in (("inputs", ports), ("outputs", outs)):
        ordered = sorted(sig[name].items(), key=lambda x: (x[1]["at"]["line"], x[1]["at"]["column"]))
        require([(k, p["width"]) for k, p in ordered] == list(widths.items()), ordered)
    require(sig["parameters"] == params, sig["parameters"])
    expected = {"observer": TOP, "observer.cadence": TIMER, "observer.region": DECODER}
    if kind == "module":
        expected.update({"observer.cadence.check": BOUND, "observer.region.check": BOUND})
    defs = art["ir"]["definitions"]
    graph = art["source-graph"]
    keys = {"blocks.sampling", "blocks.address"}
    if kind == "module":
        keys.add("blocks.compare")
    require({item["key"] for item in graph["bindings"]} == keys, graph)
    files = {f["path"] for f in graph["files"]}
    sources = set(expected.values()) | {"lib/blocks/address.xum", "lib/blocks/sampling.xum"}
    if kind == "module":
        sources.add("common/blocks/compare.xum")
    require(files == sources, (files, sources))
    for target in ("map", "netmap"):
        mapping = art[target]
        require(set(mapping["sources"]) == files, "wrong source coverage")
        actual = {path: defs[k]["source"] for path, k in mapping["paths"].items()}
        require(actual == expected and set(mapping["paths"].values()) == set(defs), actual)
    regs = {f"{path}.{name}": sig["width"] for path, unit in art["map"]["paths"].items()
            for name, sig in defs[unit]["signals"].items() if sig["role"] == "register"}
    require(regs == {"observer.cadence.current": outs["phase"], "observer.cadence.emitted": 1}, regs)
    return ports, outs


def cache(reply, previous, files):
    # Preserve state paths independently of sharing a specialization.
    art = reply["artifacts"]
    defs = art["ir"]["definitions"]
    dirty = {key for key, unit in defs.items() if key not in previous or unit["source"] in files}
    while True:
        parents = {key for key, unit in defs.items() if any(
            child["definition"] in dirty for child in unit.get("instances", {}).values())}
        if parents <= dirty:
            break
        dirty.update(parents)
    require(set(reply["rebuilt"]) == dirty and set(reply["reused"]) == set(defs) - dirty,
            (reply["rebuilt"], dirty))
    paths = art["map"]["paths"]
    return dict(instances=len(paths)-1, definitions=len(defs), rebuilt=len(dirty),
                rebuilt_paths=sorted(p for p, key in paths.items() if key in dirty))


def replay(work, compiler, roots, params, rows, pins):
    inputs, outputs = pins
    events = []
    for row in rows:
        for key in ("before", "expect"):
            # Cold control state is unknown. The combinational decoder
            # already sees the request and address before the first reset.
            values = {name: word(val, outputs[name]) for name, val in row.get(key, row["expect"]).items()}
            if key not in row:
                values.update(phase="x" * outputs["phase"], pulse="x")
            events.append((dict(row["inputs"], clk=int(key == "expect")),
                           {name: values[name] for name in outputs}))
    cmd = [compiler, TOP]
    for root in roots:
        cmd.extend(("--library-root", root))
    for key, value in params.items():
        cmd.extend(("-P", f"{key}={value}"))
    case = Case(work.name, "observer", (work / TOP).read_text(), inputs, outputs, params, events, {})
    return hardware(work, cmd, case)


def wrong_intent(work, compiler, roots, params, reply, other):
    actual = [dict(expect=row["after"], before=row["before"]) for row in reply["trace"][:-1]]
    fault = mismatches(actual, other)
    (work / "other.jsonl").write_text("".join(json.dumps(row) + "\n" for row in other))
    req = dict(version=1, top=TOP, params=params, sim="other.jsonl", library_roots=roots)
    got = cold(compiler, work, req, ok=not fault["count"])
    if fault["count"]:
        diag = got["diagnostic"]
        event = diag["event"]
        first = dict(fault["first"])
        first["index"] = first.pop("sample")
        require(diag["code"] == "E_MISMATCH" and all(event[k] == v for k, v in first.items()),
                (diag, first))
    else:
        require(reply["trace"] == got["trace"], "masked edit unexpectedly visible")
    return fault


def project(compiler, kind, point):
    base = caller(kind, point)
    reference = {policy: vectors(*point, policy is not None, policy == "joint")
                 for policy in (None, "joint", "timer")}
    result = {}
    with TemporaryDirectory() as temp:
        work = Path(temp)
        roots = stage(work, kind)
        with session(work, compiler, TOP, roots, base) as run:
            def evaluate(policy, files=(), previous=None):
                changed = sorted(set(files) - {TOP})
                params = caller(kind, point, policy)
                rows = reference[policy]
                reply = run(rows, params=params)
                art = reply["artifacts"]
                trace = [dict(expect=row["after"], before=row["before"]) for row in reply["trace"][:-1]]
                require(not mismatches(trace, rows)["count"], "all-edge reference disagreement")
                pins = shape(art, point, kind, params)
                lock = check_lock(work, compiler, roots, params, changed)
                cache_info = cache(reply, previous or {}, files)
                result[policy or "original"] = dict(
                    samples=len(rows), **cache_info, edits=list(files), repin=changed,
                    cost=replay(work, compiler, roots, params, rows, pins))
                if policy:
                    other = reference["joint" if policy == "timer" else "timer"]
                    result[policy]["other_intent"] = wrong_intent(work, compiler, roots, params, reply, other)
                return reply, lock

            first, initial_lock = evaluate(None)
            if point == POINTS[0]:
                relocate(work, compiler, roots)
                result["isolated"] = isolated(work, compiler, roots, reference[None])
                result["rejected"] = recover(work, compiler, roots, kind)
            warm = run(reference[None])
            require(not warm["rebuilt"] and warm["plan_reused"], "unchanged replay rebuilt")
            for policy in ("joint", "timer"):
                changeset = changes(kind, policy == "joint")
                files = [item[0] for item in changeset]
                with edits(work, changeset):
                    current, _ = evaluate(policy, files, first["artifacts"]["ir"]["definitions"])
                restored = run(reference[None])
                cache(restored, current["artifacts"]["ir"]["definitions"], files)
                for field in ("artifacts", "trace"):
                    require(restored[field] == first[field], f"rollback changed {field}")
                changed = result[policy]["repin"]
                require(check_lock(work, compiler, roots, base, changed) == initial_lock, "lock changed")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    compiler = parser.parse_args().compiler.resolve(strict=True)
    report = {}
    for point in POINTS:
        key = "/".join(map(str, point))
        report[key] = {kind: project(compiler, kind, point) for kind in VARIANTS}
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
