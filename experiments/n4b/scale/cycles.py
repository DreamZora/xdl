"""V1 cold/warm pairs across both expansion guards and actual repairs."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...conv.edits.session import fingerprint, memory_kib, session
from ...n4a.edits.scale.cycles import pair
from ...stage7d.check_session import request
from ...stage7d.measure import digest
from . import IMAGES, TOP, group, layout, project, stimulus
from .native import budget


def message(work, n):
    project(work, n)
    files = sorted(p.name for p in work.glob("*.xum") if p.stem != TOP)
    return dict(version=1, top="Fabric.xum", libs=files, images=IMAGES, emit=["sv"])


def boundary(w, compiler, counts, timing):
    saved = []
    with session(w, compiler, True) as warm:
        for n in counts:
            for f in w.iterdir():
                f.unlink()
            msg = message(w, n)
            if timing:
                msg.update(timing=["clock.xumt"])
            else:
                msg.update(sim="vectors.jsonl")
                stimulus(w, n, 4)
            failure = ("E_LIMIT" if timing else "E_TARGET") if n == counts[1] else None
            ans = pair(w, compiler, warm, msg, failure)
            if failure:
                saved.append(dict(n=n, diagnostic=ans["diagnostic"]))
            else:
                if not timing and ans["trace"][-1]["checked"] != 4:
                    raise ValueError("incomplete boundary replay")
                saved.append(dict(n=n, sv=fingerprint(ans["artifacts"]["sv"]),
                                  rebuilt=ans["rebuilt"], reused=ans["reused"]))
    if saved[0]["sv"] != saved[2]["sv"]:
        raise ValueError("output changed across rollback")
    return saved


def cycle(w, compiler, n, edits):
    msg = message(w, n)
    stimulus(w, n, 4)
    sim = msg | dict(sim="vectors.jsonl")
    path = w/"Fabric.xum"
    normal = path.read_text()
    swapped = group(TOP, layout(n), swap=True)
    broken = group(TOP, layout(n), broken=True)
    with session(w, compiler, True) as warm:
        base = pair(w, compiler, warm, msg)
        pair(w, compiler, warm, sim, None if n == 16 else "E_TARGET")
        path.write_text(swapped)
        swap = pair(w, compiler, warm, msg)
        if swap["rebuilt"] != [TOP] or base["artifacts"] == swap["artifacts"]:
            raise ValueError("incorrect rebuild after changing two outputs")
        failure = pair(w, compiler, warm, sim, "E_MISMATCH" if n == 16 else "E_TARGET")
        if n == 16:
            info = failure["diagnostic"]["event"]
            if ((info["phase"], info["index"], info["signal"]) != ("after", 2, "y0")
                    or info["expected"] == info["actual"] or len(failure["trace"]) != 1):
                raise ValueError("did not catch swapped fetch handshake")
        path.write_text(broken)
        error = pair(w, compiler, warm, msg, "E_NAME")
        path.write_text(normal)
        restored = pair(w, compiler, warm, msg)
        if restored["artifacts"] != base["artifacts"]:
            raise ValueError("stale output after repair")
        schedule = [(swapped, swap, [TOP]), (broken, error, None), (swapped, swap, []), (normal, base, [TOP])]
        waits, memory = [], {0: memory_kib(warm)}
        for i in range(edits):
            source, expected, rebuild = schedule[i % 4]
            begin = perf_counter_ns()
            path.write_text(source)
            reply = request(warm, msg)
            waits.append(perf_counter_ns()-begin)
            if rebuild is None:
                if reply != expected:
                    raise ValueError("cold/warm diagnostic drift")
            elif reply.get("artifacts") != expected["artifacts"] or reply["rebuilt"] != rebuild:
                raise ValueError(f"cold/warm drift at edit {i+1}")
            if (i+1) % 100 == 0 or i+1 == edits:
                memory[i+1] = memory_kib(warm)
        waits.sort()
        return dict(edits=edits, memory=memory, p50_ns=waits[edits//2-1],
                    p95_ns=waits[(edits*95+99)//100-1], rebuilt=edits//2, rejected=edits//4,
                    base=fingerprint(base["artifacts"]["sv"]), swapped=fingerprint(swap["artifacts"]["sv"]),
                    diagnosis=error["diagnostic"], swapped_sim=failure["diagnostic"])


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--legacy-records", action="store_true",
                     help="check the pre-stage-23 expansion guard with a historical compiler")
    cli.add_argument("--json", type=Path, required=True)
    args = cli.parse_args()
    budget()
    compiler = args.compiler.resolve(strict=True)
    result = dict(compiler=digest(compiler))
    simulation = [88, 89, 88] if args.legacy_records else [99, 100, 99]
    for name, counts in (("simulation", simulation), ("timing", [1007, 1008, 1007])):
        with TemporaryDirectory() as t:
            result[name] = boundary(Path(t), compiler, counts, name == "timing")
            print(name, flush=True)
    for n in (16, 1537):
        with TemporaryDirectory() as t:
            result[str(n)] = cycle(Path(t), compiler, n, 4 if args.quick else 1000)
            print(n, flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
