"""Compile and execute a real turn per leaf. The last shape probes a simulation limit."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...conv.edits.session import session
from ...interconnect.measure import build, cold, environment
from ...r5.edits import fingerprint
from ...stage7a.runner import invoke
from ...stage7d.check_session import request
from ...stage7d.long_session import apply, encode
from . import scale

LIMIT = 1 << 20
# EDGE and SIZES also describe the archived pre-stage-23 report.
EDGE = (24407, 24408)
SHARED_EDGE = (24965, 24966)
SIZES = (*scale.SIZES, *EDGE)
TOP = scale.TOP + ".xum"
ARCHIVE = Path(__file__).with_name("capacity.json")


def inputs(size, *, generator=scale):
    files, graph = generator.generate(size)
    rows, vectors = generator.workload(size)
    top, = (path for path in files if Path(path).stem == generator.TOP)
    manifest = dict(top=top, children=size, libraries=sorted(files.keys()-{top}),
                    sources={p: fingerprint(s) for p, s in files.items()}, vectors=fingerprint(vectors))
    files.update({"project.json": encode(manifest)+"\n", "run.jsonl": vectors})
    want = [dict(sample=n, before=b, after=a) for n, (_, a, b) in enumerate(rows, 1)]
    want.append(dict(samples=len(rows), checked=len(rows), status="ok", engine="interpreter"))
    return files, graph, manifest, want


def check_cost(size, counts, edge=EDGE):
    leaves = sum(scale.widths(size))
    records = 1 + size + counts["signals"] + counts["nodes"]
    if edge == SHARED_EDGE:
        # Each Turn has exactly one reset literal. GrantBank and DmaMatrix
        # have no constants. Only the first Turn pays for this shared node.
        records -= leaves - 1
    if (counts["children"] != size or counts["clock_bindings"] != size or counts["depth"] != 2
            or counts["register_bits"] != leaves or counts["copies"]["Turn"] != leaves
            or (records <= LIMIT) != (size <= edge[0])):
        raise ValueError(f"unexpected state or expansion for {size}")
    return records


def probe(work, compiler, size, edge=SHARED_EDGE):
    files, graph, manifest, want = inputs(size)
    apply(work, {}, files)
    result, args = build(work, compiler, [TOP, *manifest["libraries"]],
                         top=scale.TOP, graph=graph, children=size)
    stats = result["cold"]
    result["records"] = check_cost(size, result["counts"], edge)
    result["vectors_sha256"] = manifest["vectors"]
    for target in ("rtlil", "gates"):
        _, stats[target] = cold(work, [compiler, *args, "--emit", target])
    if size == edge[1]:
        # The separate V1 probe must reject it, including a warm retry.
        return result
    cmd = [compiler, *args, "--sim", "run.jsonl"]
    raw, stats["interpreter"] = cold(work, cmd)
    lines = [(encode(entry)+"\n").encode() for entry in want]
    if raw != b"".join(lines):
        raise ValueError(f"{size}: different observation from the independent selection history")
    bad, _ = scale.generate(size, exchange=True)
    (work / TOP).write_text(bad[TOP])
    error = invoke(work, cmd, timeout=120)
    failure = "E_MISMATCH: sample 14 phase=before signal=dma0 expected=8421248 actual=8355967"
    if error.returncode != 1 or failure not in error.stderr or error.stdout.encode() != b"".join(lines[:13]):
        raise ValueError(f"{size}: undetected bank exchange: {error.stderr[:140]}")
    result.update(samples=len(want)-1, exchanged=error.stderr.partition(" inputs=")[0])
    return result


def boundary(compiler, edge=SHARED_EDGE):
    previous, report = {}, []
    with TemporaryDirectory(prefix="xumi-r6c-edge-") as tmp:
        work = Path(tmp)
        with session(work, compiler, errors=True) as warm:
            for size in (edge[0], edge[1], edge[0]):
                files, _, manifest, want = inputs(size)
                apply(work, previous, files)
                msg = dict(version=1, top=TOP, libs=manifest["libraries"], emit=["sv"],
                           sim="run.jsonl", engine="interpreter")
                with session(work, compiler, errors=size == edge[1]) as fresh:
                    cold_reply = request(fresh, msg)
                reply = request(warm, msg)
                if size == edge[1]:
                    err = reply["diagnostic"]
                    if (encode(reply) != encode(cold_reply) or reply["ok"] is not False
                            or "trace" in reply or "artifacts" in reply or err["code"] != "E_TARGET"
                            or err["primary"]["file"] != TOP or str(LIMIT) not in err["message"]):
                        raise ValueError("unexpected expansion diagnostic")
                    report.append(dict(children=size, code=err["code"], primary=err["primary"]))
                else:
                    rebuilt = {"DmaMatrix", "GrantTail"} if previous else set(generate_names(manifest))
                    if (reply["ok"] is not True or cold_reply["ok"] is not True
                            or sorted(reply["rebuilt"]) != sorted(rebuilt)
                            or reply["artifacts"] != cold_reply["artifacts"]
                            or encode(reply["trace"]) != encode(want)
                            or encode(cold_reply["trace"]) != encode(want)):
                        raise ValueError(f"incorrect recovery at {size} children")
                    report.append(dict(children=size, rebuilt=sorted(rebuilt),
                                       sv_sha256=fingerprint(reply["artifacts"]["sv"])))
                previous = files
    return report


def generate_names(manifest):
    return [Path(p).stem for p in manifest["sources"]]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--legacy-records", action="store_true",
                     help="use the pre-stage-23 unshared literal budget")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    report = environment({"interpreter": compiler}, Path(scale.__file__))
    edge = EDGE if args.legacy_records else SHARED_EDGE
    for size in scale.SIZES[:1] if args.quick else (*scale.SIZES, *edge):
        with TemporaryDirectory(prefix="xumi-r6c-scale-") as tmp:
            result = probe(Path(tmp), compiler, size, edge)
        report["projects"][str(size)] = result
        print(size, "children", result["records"], "records", result.get("samples", 0), "samples",
              flush=True)
    if not args.quick:
        report["edge"] = boundary(compiler, edge)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
