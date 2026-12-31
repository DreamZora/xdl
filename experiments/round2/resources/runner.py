"""Frozen public edits with a fresh cold process and a warm process per sequence."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...conv.edits import resources as conv
from ...conv.edits.session import diagnostic, fingerprint, session
from ...stage7d.check_session import request
from ...stage7d.long_session import apply, encode
from ...stage8b.resources import runner as ram
from ..banks import RAM
from .report import TARGETS, attach, changes, collect, lineage

EMIT = ["ir", "netmap", *TARGETS]


def report_pair(art, files, images, params, rounds, previous):
    """Exclude compiler, JSON transport and synthesis. Time serialization separately."""
    samples = []
    for i in range(rounds):
        times = {}
        for enabled in ((True, False) if i % 2 else (False, True)):
            start = perf_counter_ns()
            outputs, report = collect(art, files, images, params, enabled)
            if enabled:
                diff = changes(previous, report)
                cone = lineage(diff, report)
            times[enabled] = perf_counter_ns() - start
            if enabled:
                on = outputs
                start = perf_counter_ns()
                text = encode([report, diff, cone]).encode()
                serialize = perf_counter_ns() - start
                if i == 0:
                    reference = text
                if reference != text:
                    raise ValueError("inconsistent reports")
            else:
                off = outputs
        if off != on:
            raise ValueError("reporting changed hardware digest")
        samples.append([times[False], times[True], serialize])
    return dict(samples_ns=samples, report_bytes=len(reference))


def compare(work, binary, warm, msg, expected):
    with session(work, binary) as cold:
        fresh = request(cold, msg)
    current = request(warm, msg)
    same = request(warm, msg)
    names = set(fresh["rebuilt"])
    for response, rebuilt in [(fresh, names), (current, expected), (same, set())]:
        if (response["ok"] is not True or set(response["rebuilt"]) != rebuilt
                or set(response["reused"]) != names - rebuilt
                or encode(response["artifacts"]) != encode(fresh["artifacts"])):
            raise ValueError("changed artifacts or unexpected invalidation")
    return current["artifacts"]


def record(art, files, images, params, previous, expected, archive, rounds):
    original = fingerprint(encode(art))
    if original != archive["artifacts_sha256"]:
        raise ValueError("cannot reuse evidence from another version")
    outputs, live = collect(art, files, images, params)
    reference = {k: v["sha256"] for k, v in archive["outputs"].items()}
    if outputs != reference:
        raise ValueError("hardware changed since the frozen run")
    result = dict(artifacts_sha256=original, outputs=outputs, estimate=live["estimate"],
                  rebuilt=sorted(expected))
    if previous is not None:
        diff = changes(previous, live)
        cone = lineage(diff, live)
        if cone["rebuilt"] != sorted(expected) or previous["outputs"] == outputs:
            raise ValueError("incorrect dependency cone or stale outputs")
        result.update(changes=diff, direct=cone["direct"])
        if rounds:
            result["cost"] = report_pair(art, files, images, params, rounds, previous)
    if fingerprint(encode(art)) != original:
        raise ValueError("mutated IR, map or output")
    return live, result


def run_ram(work, binary, name, edits, archive, rounds, quick):
    snapshots = {}
    previous = None
    with session(work, binary) as warm:
        for label, (depth, initial) in zip(("before", "after", "undo"), (*edits, edits[0])):
            case = ram.Case("read_old", 8, depth)
            msg = dict(version=1, top="ram.xum", params=case.params, emit=EMIT)
            source = RAM.read_text()
            images = {}
            if initial:
                source = ram.edit(source, "depth D", "depth D init CODE")
                msg["images"] = dict(CODE="code.hex")
                images["CODE"] = "".join(f"{v:02x}\n" for v in initial)
                (work / "code.hex").write_text(images["CODE"])
            files = {"ram.xum": source}
            (work / "ram.xum").write_text(source)
            art = compare(work, binary, warm, msg, {"Ram"})
            ram.verify_files(work, binary, case, art, initial, previous is not None)
            frozen = archive["edits"][name]["after" if label == "after" else "before"]
            live, result = record(art, files, images, case.params, previous, {"Ram"}, frozen,
                                  rounds if label == "after" else 0)
            if label != "undo":
                outputs = {k: v["sha256"] for k, v in frozen["outputs"].items()}
                result["synthesis"] = attach(live, "Ram", "Ram", outputs, frozen["counts"])
            if label == "undo" and live != base:
                raise ValueError("RAM rollback failed")
            if label == "before":
                base = live
            if not quick and label != "undo":
                for t in TARGETS:
                    original, summary = ram.synthesize(work, case, t, art[t], initial)
                    if ram.inventory(work, case, t, summary) != frozen["counts"][t]:
                        raise ValueError(f"RAM changed: {name} {label} {t}")
                    ram.replay(work, case, ram.observations(case, initial), original, None)
            previous = live
            snapshots[label] = result
    return snapshots


def run_conv(work, binary, archive, rounds, quick):
    command = conv.materialize(work, binary)
    files = {p.name: p.read_text() for p in work.glob("*.xdl")}
    msg = dict(version=1, top="Conv.xdl", libs=command[3::2], emit=EMIT)
    snapshots = {}
    previous = None
    old = files
    frozen = archive["snapshots"]
    with session(work, binary, errors=True) as warm:
        for label, current, expected in [("base", files, set(conv.GRAPH)), *conv.steps(files)]:
            if "bias" in label:
                continue
            apply(work, old, current)
            old = current
            if label == "bad_bank":
                snapshots[label] = diagnostic(request(warm, msg), expected, current)
                continue
            art = compare(work, binary, warm, msg, expected)
            if label == "fix_bank":
                if fingerprint(encode(art)) != snapshots["mirror"]["artifacts_sha256"]:
                    raise ValueError("failed build poisoned restored snapshot")
                snapshots[label] = dict(rebuilt=[])
                continue
            original = "base" if label.startswith("undo") else label
            changed = None
            if previous:
                updated = [name for name, text in current.items()
                           if fingerprint(text) != previous["files"][name]]
                changed, = updated
            conv.verify(work, command, art, changed)
            live, result = record(art, current, {}, {}, previous, expected, frozen[original],
                                  rounds if label in ("mirror", "shared") else 0)
            count = 9 if original == "mirror" else 8
            ref = conv.inventory(art, current, count)
            if (live["estimate"]["storage_bits"] != ref["memory_bits"]
                    or live["estimate"]["register_bits"] != ref["register_bits"]
                    or ref != frozen[original]["inventory"]):
                raise ValueError("wrong expansion under repetition")
            if label.startswith("undo") and live != base:
                raise ValueError(f"Conv rollback failed for {label}")
            if label == "base":
                base = live
            if label in ("base", "mirror"):
                measured = frozen[f"{label}_queue"]
                if not quick:
                    measured = {t: conv.synth_queue(work, art, t, count) for t in TARGETS}
                    if measured != frozen[f"{label}_queue"]:
                        raise ValueError("different queue synthesis")
                # synth_queue checked each collected bank independently (2 × 32, 1R1W).
                stats = {t: dict(raw_memory_bits=m["raw_banks"] * 64, raw_flops=m["raw_flops"],
                                 raw_read_ports=m["raw_banks"], raw_write_ports=m["raw_banks"],
                                 mapped_flops=m["mapped_flops"], mapped_comb_cells=m["mapped_comb"],
                                 shared_bits=m["shared_bits"]) for t, m in measured.items()}
                outputs = {k: v["sha256"] for k, v in frozen[label]["outputs"].items()}
                result["synthesis"] = attach(live, "Conv.queue", "TileQueue", outputs, stats)
            previous = live
            snapshots[label] = result
    return snapshots


def run(binary, archive, rounds, quick):
    results = {}
    for name, edits in ram.EDITS.items():
        with TemporaryDirectory(prefix="xumi-res-") as tmp:
            results[name] = run_ram(Path(tmp), binary, name, edits, archive["ram"], rounds, quick)
    with TemporaryDirectory(prefix="xumi-res-") as tmp:
        results["conv"] = run_conv(Path(tmp), binary, archive["conv"], rounds, quick)
    return results
