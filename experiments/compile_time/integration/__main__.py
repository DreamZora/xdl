"""Replay the two registered tensor jobs and migrate their public parameters."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from ...conv.edits.session import session
from ...interconnect.edits import normalized
from ...stage7d.check_session import request
from ...stage7d.long_session import encode
from ...stage78lang import require
from ...stage93.increment.replay import check_reuse, inventory
from ...stage102.tensor.edits import rejected
from ...stage102.tensor.hardware import export, hardware
from ...stage102.tensor.project import build, census, FORMATS, simulate
from ...stage102.tensor.reference import JOBS, trace
from .design import PRODUCT, ROOTS, TOP, materialize, parameters, source

HERE = Path(__file__).resolve().parent
PROOF = HERE.parents[2] / "docs/measurements/stage-102/tensor"
EMIT = ["source-graph", "signature", "ir", "map", "netmap", *FORMATS]


def old_project(work, base, name, job, case, archive):
    args = materialize(work, base, job, "original")
    old = json.loads((PROOF / "small.json").read_text())[name]
    actual = census(work, args, job, case)
    require(actual == old["ir"] and simulate(work, args, job, case) == old["simulation"], name)
    paths = export(work, args)
    proof = json.loads((PROOF / "hardware.json").read_text())[name]["hardware"]
    if archive is None:
        require(hardware(work, paths, case) == proof, "stage-102 hardware cost changed")
    else:
        previous = archive / ("narrow" if name == "narrow" else "wide-outputs")
        for fmt in FORMATS:
            path = paths[fmt]
            data = (work / path).read_bytes()
            require(data == (previous / path).read_bytes() and len(data) == proof[fmt]["bytes"],
                    (name, fmt, "stage-102 export changed; rerun without the archive"))
    plain = {fmt: build(work, args, "--emit", fmt, "--no-source-comments") for fmt in FORMATS}
    for version in ("derived", "function"):
        (work / TOP).write_text(source(version))
        rejected(work, args, "E_NAME", "got const", "--emit", "ir")
    (work / TOP).write_text(source("original"))
    return actual, plain


def lost_column(job, case):
    """First product that should reach the last column on the top-right tile."""
    accepted = 0
    for i, (inputs, _, before) in enumerate(case.rows):
        if inputs["rst"]:
            accepted = 0
        elif inputs["valid_in"] and before["ready_in"]:
            if accepted == job.k * (job.params["X"] - 1):
                n = i + job.latency
                want = case.rows[n][1]["partial"]
                last = (job.n - 1) % job.cols
                got = want % (1 << (32 * job.rows * last))
                require(got != want and job.m > job.rows and last > 0, "weak tail fault")
                return dict(kind="sample", index=n + 1, phase="after", signal="partial",
                            inputs=case.rows[n][0], expected=want, actual=got)
            accepted += 1
    raise ValueError("right boundary never activated")


def verify(work, exe, params, a, expected_change):
    cmd = [exe, TOP, "--no-source-comments"]
    for root in ROOTS:
        cmd.extend(["--library-root", root])
    for key, value in params.items():
        cmd.extend(["-P", f"{key}={value}"])
    opts = ["--verify-map", "netmap.json"]
    stale = changed and (work / "netmap.json").exists()
    if stale:
        rejected(work, cmd, "E_STALE_MAP", changed, *opts)
    (work / "netmap.json").write_text(encode(a["netmap"]))
    for target in FORMATS:
        (work / target).write_text(a[target])
        opts += ["--verify-" + target, target]
    status = json.loads(build(work, cmd, *opts))
    require(status == dict(ok=True, top="engine", verified=["map", *sorted(FORMATS)]), status)
    return bool(stale)


def steps(work, job):
    params = parameters(job, "function")
    f = source("function")
    leaf = (work / PRODUCT).read_text()
    yield "original", source("original"), job.params, leaf
    yield "derived", source("derived"), params, leaf
    for key, value in dict(X=job.params["X"], Y=job.params["Y"], D=job.depth).items():
        yield "override_" + key, source("derived"), params | {key: value}, leaf
    yield "function", f, params, leaf
    yield "repeat", f, params, leaf
    yield "division", f.replace("$floor_div(extent, span)", "extent / span"), params, leaf
    yield "missing_root", f, params, leaf
    yield "repair", f, params, leaf
    yield "lost_column", f.replace("? span : rest", "? span : rest - 1"), params, leaf
    yield "repair_tail", f, params, leaf
    yield "leaf", f, params, leaf.replace("smul(a, b)", "smul(b, a)")
    yield "repair_leaf", f, params, leaf
    yield "rollback", source("original"), job.params, leaf


def rejected_step(work, label, response, job, case, expected):
    d = response["diagnostic"]
    span = d["primary"]
    line = (work / TOP).read_text().splitlines()[span["line"] - 1]
    site = line[span["column"] - 1:span["end_column"] - 1]
    require(span["file"] == TOP and "artifacts" not in response, d)
    result = dict(code=d["code"], site=site, line=span["line"], column=span["column"])
    if label == "lost_column":
        event = lost_column(job, case)
        sample = event["index"]
        require(d["code"] == "E_MISMATCH" and d["event"] == event and
                response["trace"] == expected[:sample - 1], d)
        result.update(sample=sample, output="partial", column_index=(job.n - 1) % job.cols)
    else:
        require("trace" not in response, d)
        if label == "division":
            require(d["code"] == "E_DIV" and site == "/" and "tail_count" in d["message"], d)
        elif label == "missing_root":
            require(d["code"] == "E_IMPORT" and site == "tensor.results", d)
        else:
            require(d["code"] == "E_PARAM" and site == label[-1] and "cannot override" in d["message"], d)
    return result


def check_case(work, base, exe, name, archive):
    job = JOBS[name]
    case = trace(job)
    old, plain = old_project(work, base, name, job, case, archive)
    rows = [dict(inputs=i, expect=a, **({"before": b} if b else {})) for i, a, b in case.rows]
    (work / "check.jsonl").write_text("".join(encode(r) + "\n" for r in rows))
    expected = [dict(sample=i, before=b, after=a) for i, (_, a, b) in enumerate(case.rows, 1)]
    expected.append(dict(checked=len(rows), samples=len(rows), engine="interpreter", status="ok"))
    results = {}
    previous, previous_paths, files = {}, None, None
    with session(work, exe, errors=True) as warm:
        for label, text, params, leaf in steps(work, job):
            (work / TOP).write_text(text)
            (work / PRODUCT).write_text(leaf)
            msg = dict(version=1, top=TOP, params=params, sim="check.jsonl",
                       library_roots=ROOTS, emit=EMIT, no_source_comments=True)
            if label == "missing_root":
                msg["library_roots"] = ["grid", "stdlib"]
            fault = label.startswith("override_") or label in ("missing_root", "division", "lost_column")
            hot = request(warm, msg)
            require(hot["ok"] != fault, (label, hot.get("diagnostic")))
            with session(work, exe, errors=fault) as cold:
                fresh = request(cold, msg)
            require(normalized(fresh) == normalized(hot), (label, "hot != cold"))
            if fault:
                results[label] = rejected_step(work, label, hot, job, case, expected)
                continue

            a = hot["artifacts"]
            require(set(a) == set(EMIT) and hot["trace"] == expected, (label, "incorrect trace"))
            if label == "leaf":
                require(a["sv"] != plain["sv"], label)
            else:
                for fmt in FORMATS:
                    require(a[fmt] == plain[fmt], (name, label, fmt))
            graph = a["source-graph"]
            require({b["key"]: b["path"] for b in graph["bindings"]} == old["libraries"], label)
            sources = {f["path"]: f["sha256"] for f in graph["files"]}
            require(sources == a["netmap"]["sources"], label)
            if files is None:
                files = set(sources)
            require(set(sources) == files and len(files) == old["files"], label)
            where = dict(files=sources, children=old["instances"], top=TOP, name=label)
            size = inventory(where, a)
            require((size["register_bits"], size["memory_bits"], size["definitions"]) ==
                    (old["registers"], old["storage_bits"], old["specializations"]), size)
            require(a["signature"]["parameters"] == params and
                    a["ir"]["definitions"]["engine"]["parameters"] == params and
                    a["map"]["definitions"]["engine"]["parameters"] == params, label)
            for side, ref in (("inputs", job.ports.inputs), ("outputs", job.ports.outputs)):
                ports = a["signature"][side]
                require({k: v["width"] for k, v in ports.items()} == ref, label)
            paths = a["map"]["paths"]
            if previous_paths is None:
                previous_paths = paths
                original = a
            require(paths == previous_paths, label)
            if label == "rollback":
                require(a == original, "rollback changed a product or map")
            defs = a["ir"]["definitions"]
            rebuilt = {"engine"}
            if label == "original":
                rebuilt = set(defs)
            if label in ("leaf", "repair_leaf"):
                rebuilt |= {k for k, d in defs.items() if d["source"].startswith("grid/")}
            elif label == "repair_tail":
                rebuilt.add(paths["engine.mesh"])
            elif label in ("repeat", "repair"):
                rebuilt.clear()
            check_reuse(hot, sorted(rebuilt), defs)
            check_reuse(fresh, sorted(defs), defs)
            changed = {k for k, v in previous.items() if sources[k] != v}
            expected_change = {
                "derived": TOP, "function": TOP, "leaf": PRODUCT, "repair_leaf": PRODUCT,
                "rollback": TOP,
            }.get(label)
            require(changed == ({expected_change} if expected_change else set()), (label, changed))
            result = dict(rebuilt=sorted(rebuilt), reuse=len(hot["reused"]), plan=hot["plan_reused"],
                          stale=verify(work, exe, params, a, expected_change))
            if label in ("original", "derived", "function"):
                result.update(public=params, lines=len(text.splitlines()), **size)
            results[label] = result
            previous = sources
    return results


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        raise SystemExit("usage: python3 -m experiments.compile_time.integration OLD NEW [STAGE102_OUTPUTS]")
    base, exe, *archived = [Path(p).resolve(strict=True) for p in sys.argv[1:]]
    report = {}
    for key in ("narrow", "wide"):
        with TemporaryDirectory() as tmp:
            report[key] = check_case(Path(tmp), base, exe, key, archived[0] if archived else None)
    print(json.dumps(report, sort_keys=True, indent=2))
