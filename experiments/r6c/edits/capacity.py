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
EDGE = (24407, 24408)
SIZES = (*scale.SIZES, *EDGE)
TOP = scale.TOP + ".xdl"
ARCHIVE = Path(__file__).with_name("capacity.json")


def inputs(size):
    files, graph = scale.generate(size)
    rows, vectors = scale.workload(size)
    manifest = dict(top=TOP, children=size, libraries=sorted(files.keys()-{TOP}),
                    sources={p: fingerprint(s) for p, s in files.items()}, vectors=fingerprint(vectors))
    files.update({"project.json": encode(manifest)+"\n", "run.jsonl": vectors})
    want = [dict(sample=n, before=b, after=a) for n, (_, a, b) in enumerate(rows, 1)]
    want.append(dict(samples=len(rows), checked=len(rows), status="ok", engine="interpreter"))
    return files, graph, manifest, want


def check_cost(size, counts):
    leaves = sum(scale.widths(size))
    records = 1 + size + counts["signals"] + counts["nodes"]
    if (counts["children"] != size or counts["clock_bindings"] != size or counts["depth"] != 2
            or counts["register_bits"] != leaves or counts["copies"]["Turn"] != leaves
            or (records <= LIMIT) != (size != EDGE[1])):
        raise ValueError(f"unexpected state or expansion for {size}")
    return records


def probe(work, compiler, size):
    files, graph, manifest, want = inputs(size)
    apply(work, {}, files)
    result, args = build(work, compiler, [TOP, *manifest["libraries"]],
                         top=scale.TOP, graph=graph, children=size)
    stats = result["cold"]
    result["records"] = check_cost(size, result["counts"])
    result["vectors_sha256"] = manifest["vectors"]
    for target in ("rtlil", "gates"):
        _, stats[target] = cold(work, [compiler, *args, "--emit", target])
    if size == EDGE[1]:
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


def boundary(compiler):
    previous, report = {}, []
    with TemporaryDirectory(prefix="xdl-r6c-edge-") as tmp:
        work = Path(tmp)
        with session(work, compiler, errors=True) as warm:
            for size in (EDGE[0], EDGE[1], EDGE[0]):
                files, _, manifest, want = inputs(size)
                apply(work, previous, files)
                msg = dict(version=1, top=TOP, libs=manifest["libraries"], emit=["sv"],
                           sim="run.jsonl", engine="interpreter")
                with session(work, compiler, errors=size == EDGE[1]) as fresh:
                    cold_reply = request(fresh, msg)
                reply = request(warm, msg)
                if size == EDGE[1]:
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
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    report = environment({"interpreter": compiler}, Path(scale.__file__))
    for size in scale.SIZES[:1] if args.quick else SIZES:
        with TemporaryDirectory(prefix="xdl-r6c-scale-") as tmp:
            result = probe(Path(tmp), compiler, size)
        report["projects"][str(size)] = result
        print(size, "children", result["records"], "records", result.get("samples", 0), "samples",
              flush=True)
    if not args.quick:
        report["edge"] = boundary(compiler)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
