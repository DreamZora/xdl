"""Independent cold/warm first results, first mismatches and guard recovery."""
import argparse
from contextlib import ExitStack, nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..conv.edits.session import fingerprint, memory_kib, session
from ..n4b.scale import TOP, group, layout, stimulus
from ..n4b.scale.cycles import boundary, message
from ..n4b.scale.native import budget
from ..stage7d.check_session import request
from ..stage7d.measure import digest


def checked(reply, expected, swap):
    if swap:
        diag = reply["diagnostic"]
        event = diag["event"]
        if (reply["ok"] or diag["code"] != "E_MISMATCH" or "artifacts" in reply
                or (event["index"], event["phase"], event["signal"]) != (2, "after", "y0")
                or event["expected"] != expected[1]["after"]["y0"]
                or event["actual"] != expected[1]["after"]["y1"]
                or reply.get("trace") != expected[:1]):
            raise ValueError("wrong first mismatch or prefix")
        return diag
    if not reply["ok"] or reply["trace"] != expected:
        raise ValueError("incomplete first result")
    return dict(sv=fingerprint(reply["artifacts"]["sv"]), trace=reply["trace"])


def edits(work, binaries, rounds):
    msg = message(work, 16) | dict(sim="vectors.jsonl")
    stimulus(work, 16, 2)
    rows = [json.loads(s) for s in (work / msg["sim"]).read_text().splitlines()]
    expected = [dict(sample=i, before=r.get("before"), after=r["expect"])
                for i, r in enumerate(rows, 1)]
    (work / "first.jsonl").write_text(json.dumps(rows[0])+"\n")
    first = msg | dict(sim="first.jsonl")
    one = [expected[0], dict(engine="interpreter", status="ok", samples=1, checked=1)]
    samples = {key: {} for key in binaries}
    identities = {}
    with ExitStack() as stack:
        warm = {k: stack.enter_context(session(work, b, True)) for k, b in binaries.items()}
        for proc in warm.values():
            checked(request(proc, first), one, False)
        for i in range(rounds):
            for label in ("swap", "restore", "reuse"):
                swap = label == "swap"
                source = group(TOP, layout(16), swap=swap)
                for key in list(binaries)[::1 if i % 2 == 0 else -1]:
                    modes = ("cold", "warm") if i % 2 == 0 else ("warm", "cold")
                    for mode in modes:
                        start = perf_counter_ns()
                        (work / "Fabric.xum").write_text(source)
                        with (session(work, binaries[key], swap) if mode == "cold"
                              else nullcontext(warm[key])) as proc:
                            answer = request(proc, msg if swap else first)
                            elapsed = perf_counter_ns()-start
                            identity = checked(answer, expected if swap else one, swap)
                            peak = memory_kib(proc)["peak"]
                        if identities.setdefault(label, identity) != identity:
                            raise ValueError(f"{label}: cold/warm or version drift")
                        hit = mode == "warm" and label == "reuse"
                        if not swap and (answer["plan_reused"] is not hit or
                                         mode == "warm" and answer["rebuilt"] != ([] if hit else [TOP])):
                            raise ValueError("unexpected plan or rebuild")
                        series = samples[key].setdefault(f"{label}_{mode}", [])
                        series.append(dict(ns=elapsed, peak_kib=peak))
    if identities["restore"] != identities["reuse"]:
        raise ValueError("restoration mismatch")
    return dict(checks=identities, samples=samples)


def retry(work, compiler):
    msg = message(work, 16) | dict(sim="vectors.jsonl")
    stimulus(work, 16, 4)
    with session(work, compiler, True) as proc:
        error = request(proc, msg | dict(engine="orc"))
        if (error["ok"] or error["diagnostic"]["code"] != "E_TARGET"
                or "memory" not in error["diagnostic"]["message"] or error.get("trace")):
            raise ValueError(error.get("diagnostic"))
        explicit = request(proc, msg | dict(engine="interpreter"))
        if (not explicit["ok"] or explicit["trace"][-1] !=
                dict(engine="interpreter", status="ok", samples=4, checked=4)):
            raise ValueError("explicit interpreter retry failed")
        return error["diagnostic"]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "new", "orc", "json"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--rounds", type=int, default=7)
    args = cli.parse_args()
    budget()
    binaries = dict(base=args.base.resolve(strict=True), new=args.new.resolve(strict=True))
    report = dict(binaries={k: digest(p) for k, p in binaries.items()}, orc=digest(args.orc))
    with TemporaryDirectory() as tmp:
        report["edits"] = edits(Path(tmp), binaries, args.rounds)
    with TemporaryDirectory() as tmp:
        report["retry"] = retry(Path(tmp), args.orc.resolve(strict=True))
    for key, binary in binaries.items():
        with TemporaryDirectory() as tmp:
            result = boundary(Path(tmp), binary, [88, 89, 88], False)
            if report.setdefault("guard", result) != result:
                raise ValueError(f"{key}: changed guard recovery")
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
