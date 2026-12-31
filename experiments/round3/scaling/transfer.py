"""Apply frozen round-two tools without changing their supported domains."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from ...round2.names import propose
from ...round2.ranges.analyze import Cone, check
from ...round2.resources.report import TARGETS, attach, changes, check_scope, collect, lineage
from ...round2.widths.front import advice, rejection
from ...stage7a.runner import invoke
from . import STRIP
from .build import executable
from .execute import artifacts, files_for, project


def require(test, reason):
    if not test:
        raise ValueError(reason)


def deny(call, reason):
    try:
        call()
    except ValueError as err:
        require(reason in str(err), str(err))
        return str(err)
    raise ValueError(f"expected rejection: {reason}")


def diagnostics(work):
    typed = files_for("typed", 4, False)["Strip.xum"]
    suffix = files_for("suffix", 4, False)["Strip.xum"]
    context = STRIP.replace("? zero : 2", "? 0 : 2")
    report = {}
    for name, binary, source, width, code, token in (
        ("typed", "current", typed, 4, "E_SYNTAX", ":"),
        ("suffix", "current", suffix, 4, "E_SYNTAX", "0u11"),
        ("untyped", "current", context, 4, "E_TYPE", "?"),
        ("trial_untyped", "trial", context, 4, "E_TYPE", "?"),
        ("overflow", "trial", typed.replace("2045", "2048"), 4, "E_RANGE", "2048"),
        ("stale", "trial", suffix, 5, "E_TYPE", "+%"),
        ("keyword", "current", STRIP.replace("bias", "send"), 4, "E_NAME", "send"),
        ("reserved_step", "current", STRIP.replace("advance_in", "step"), 4, "E_NAME", "step"),
        ("reserved_pos", "current", STRIP.replace("phase_q", "pos"), 4, "E_NAME", "pos"),
    ):
        (work / "input.xum").write_text(source)
        p = invoke(work, [executable(binary), "input.xum", "-P", f"W={width}", "--emit", "ir"])
        d = rejection(p, source)
        require(d["code"] == code and d["token"] == token, f"{name}: {d}")
        report[name] = d | dict(advice=advice(d))
    bad = STRIP.replace("bias", "send")
    suggestion = propose(bad, "send", preferred="bias")
    require(suggestion.repaired == STRIP, "did not recover the original checked design")
    report["send_repair"] = dict(replacement=suggestion.suggested, spans=suggestion.spans)
    report["occupied"] = deny(lambda: propose(bad, "send", preferred="wide"), "occupied")
    for name in ("step", "pos"):
        report[name] = deny(lambda: propose(STRIP, name), "outside")
    return report


def ranges(ir):
    def probe(signal, width, signed=False, boxes=None, probes=(), **opts):
        cone = Cone(ir, signal, signed, unsigned={"phase_q"})
        return check(cone, width, boxes or [{}], probes, **opts)

    tested = dict(
        twice=probe("twice", 9, True),
        too_narrow=probe("twice", 8, True, probes=[dict(sample=-128)]),
        numerator=probe("n", 11, True),
        tail=probe("rounded", 8, True, [dict(phase_q=(9, 9))], [dict(phase_q=9, sample=127)]),
        unconstrained=probe("phase_q", 4, probes=[dict(phase_q=15, advance_in=1)]),
        legal_interval=probe("phase_q", 4, boxes=[dict(phase_q=(0, 9))], allowed=(0, 9)),
        legal_points=probe("phase_q", 4, boxes=[dict(phase_q=(n, n)) for n in range(10)], allowed=(0, 9)),
        ring=probe("advance", 4, probes=[dict(addr=15)], wrap=True),
    )
    require([v["status"] for v in tested.values()] == [
        "safe", "counterexample", "unknown", "unknown", "counterexample",
        "unknown", "safe", "intentional_wrap"], tested)
    require(tested["ring"]["witness"]["encoded"] == 4, "wrong ring witness")
    return tested


def snapshot(work, files):
    args = project(work, files, 4)
    return artifacts(work, executable("current"), args)


def assessment(matrix, quick):
    result = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        result["diagnostics"] = diagnostics(work)
        for log in (False, True):
            files = files_for("explicit", 4, log)
            case = matrix["current-log" if log else "current-w4"]
            art = snapshot(work, files)
            params = {} if log else {"W": 4}
            saved = deepcopy(art)
            off, _ = collect(art, files, {}, params, enabled=False)
            on, report = collect(art, files, {}, params)
            require(off == on == case["outputs"] and art == saved, "report affected artifacts")
            result[case["top"]] = info = dict(estimate=report["estimate"], paths=report["paths"])
            if not log:
                result["ranges"] = ranges(art["ir"])
                if not quick:
                    joined = attach(report, "Strip", "Strip", on, case["hardware"])
                    info["post_minus_estimate"] = {t: m["post_minus_estimate"]
                                                   for t, m in joined["measured"].items()}
                continue
            info["nonleaf"] = deny(lambda: check_scope(report, "ScaleLog", "ScaleLog", on), "only leaf")
            info["wrong_child"] = deny(lambda: check_scope(report, "ScaleLog.pipe", "ScaleLog", on), "stale")
            changed = files | {"Strip.xum": "// one new line\n" + STRIP}
            edited = snapshot(work, changed)
            _, live = collect(edited, changed, {}, params)
            info["stale_inputs"] = deny(lambda: collect(art, changed, {}, params), "stale")
            info["stale_map"] = deny(lambda: collect(edited | {"netmap": art["netmap"]},
                                                    changed, {}, params), "stale")
            for t in TARGETS:
                info["stale_"+t] = deny(lambda: collect(edited | {t: art[t]}, changed, {}, params), "stale")
            diff = changes(report, live)
            cone = lineage(diff, live)
            require(len(diff["moved"]) == 8 and not diff["edits"] and not any(diff["delta"].values())
                    and cone["direct"] == ["ScaleLog.pipe"]
                    and cone["rebuilt"] == ["ScaleLog", "Strip$W$4"], "wrong attribution")
            require(snapshot(work, files) == art, "undo changed hardware")
            info.update(edit=diff, dependency=cone)
    return result
