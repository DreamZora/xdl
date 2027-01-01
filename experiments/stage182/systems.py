"""Check incremental execution against fresh V1 and independent system oracles."""
import argparse
from collections import Counter
import json
from pathlib import Path
from shutil import copyfile, copytree
import subprocess
from tempfile import TemporaryDirectory, TemporaryFile

from ..evidence_output import new_report, save_report
from ..n5 import REV
from ..n5.build import verify as verify_n5
from ..stage102.stream.oracle import generate
from ..stage102.tensor import project, reference, workloads
from ..stage111.cases import history
from ..stage141events.__main__ import require, sandbox
from ..stage178.domains import check as feedback
from ..stage6a.oracle import _unique_object

EXPERIMENTS = Path(__file__).resolve().parents[1]


def write_inputs(root, name, rows):
    with (root / name).open("x") as f:
        for row in rows:
            print(json.dumps(row, separators=(",", ":")), file=f)


def change(root, path, old, new):
    text = (root / path).read_text()
    require(text.count(old) == 1, f"{path}: changed edit site")
    return {"overlays": {f"/case/{path}": text.replace(old, new)}}


def replay(cmd, requests, output, code):
    data = "".join(json.dumps(r) + "\n" for r in requests)
    proc = subprocess.run(cmd, input=data.encode(), stdout=output, stderr=subprocess.PIPE,
                          timeout=600)
    require(proc.returncode == code and not proc.stderr,
            ("session failed", proc.returncode, proc.stderr[:300]))
    output.seek(0)


def observations(rows, data, events, fault, engine):
    """Compare the entire good prefix, not just the last event or a checksum."""
    trace = data["trace"]
    count = fault[0] - 1 if fault else len(rows)
    require(len(trace) == count + int(not fault), (len(trace), count))
    for i in range(count):
        row = rows[i]
        expected = (dict(event=i+1, after=row["expect"]) if events else
                    dict(sample=i+1, after=row["expect"], before=row.get("before")))
        require(trace[i] == expected, f"wrong observation at {i+1}")
    if fault:
        index, signal, want, got = fault
        diag = data["diagnostic"]
        require(diag["code"] == "E_MISMATCH" and diag["event"] == dict(
            kind="event" if events else "sample", index=index, phase="after",
            signal=signal, expected=want, actual=got, inputs=rows[index - 1]["inputs"]),
            f"unexpected first error: {diag['code']} at {diag['primary']}")
        return dict(prefix=count, index=index, signal=signal, expected=want, actual=got)
    length = "events" if events else "samples"
    require(trace[-1] == {"engine": engine, "status": "ok", "checked": count, length: count},
            trace[-1])
    return trace[-1]


def check(root, exe, engine, base, cases, expected, instances, leaf, independent, fault,
          audit=None):
    cmd = [*sandbox(exe, root), "--session-v1"]
    requests = [dict(base, version=1, engine=engine, **delta) for _, delta in cases]
    events = "events" in base
    pinfile = "events" if events else "sim"
    result = {}
    # Keep at most one large comparison pair in memory. No traces are archived.
    with TemporaryFile() as session:
        replay(cmd, [dict(req, incremental=True) for req in requests], session, 1)
        for (name, _), req in zip(cases, requests, strict=True):
            bad = name == "fault"
            data = json.loads(session.readline(), object_pairs_hook=_unique_object)
            require(data["ok"] is not bad, (name, data.get("diagnostic", {}).get("code")))
            with TemporaryFile() as fresh:
                replay(cmd, [req], fresh, int(bad))
                cold = json.load(fresh, object_pairs_hook=_unique_object)
            for field in ("ok", "trace", "diagnostic", "notices"):
                require(data.get(field) == cold.get(field), (name, field, "fresh run differs"))
            del cold
            summary = observations(expected[req[pinfile]], data, events,
                                   fault if bad else None, engine)
            if bad:
                result[name] = summary
                del data
                continue
            if audit:
                summary.update(audit(data["trace"]))
            edit = data["edit"]
            fragments = edit["fragments"]
            compiled = fragments["compiled"]
            reused = fragments["reused"]
            require(fragments["instances"] == instances, (name, fragments))
            require(Counter(compiled + reused) == Counter(instances.keys()), (name, fragments))
            if name == "base":
                require(not reused and not data["plan_reused"], fragments)
            elif name in ("stimulus", "restore"):
                source = "current" if name == "stimulus" else "undo"
                require(not compiled and data["plan_reused"] and edit["plan"] == source,
                        (name, fragments))
            else:
                require(leaf in compiled and independent.issubset(reused)
                        and not data["plan_reused"], (name, fragments))
            result[name] = {"trace": summary, "plan": edit["plan"], "fragments": fragments}
            del data
        require(not session.read(1), "extra resident reply")
    return result


def short_session(cmd, requests, code=0):
    with TemporaryFile() as out:
        replay([*cmd, "--session-v1"], requests, out, code)
        rows = [json.loads(line, object_pairs_hook=_unique_object) for line in out]
    require(len(rows) == len(requests), "wrong reply count")
    return rows


def configurations(root, exe, engine):
    """A project check must not replace the neighboring source replay."""
    copytree(EXPERIMENTS.parent / "examples/mapping", root)
    cmd = sandbox(exe, root)
    common = dict(version=1, top="TraceTop.xum", libs=["TraceLane.xum"],
                  timing=["board.xumt", "right.xumt"], engine=engine, incremental=True,
                  emit=["v", "sv", "rtlil", "gates", "map", "netmap"])
    shared = dict(common, sim="shared.jsonl")
    split = dict(common, sim="split.jsonl", params={"RIGHT_STEP": 3})
    receipt = dict(version=1, top="xumi.toml", project=dict(config="split", summary=True))
    fault = split | {"sim": "shared.jsonl"}
    initial, edited, summary, wrong, restored = short_session(
        cmd, [shared, split, receipt, fault, shared], 1)
    require(summary["ok"], summary)
    report = summary["project"]
    require((report["config"], report["status"], report["checked"], report["after_values"])
            == ("split", "passed", 7, 28), report)
    require(report["engine"] == "interpreter", report)
    require(not wrong["ok"] and wrong["diagnostic"]["code"] == "E_MISMATCH", "bad split")
    event = wrong["diagnostic"]["event"]
    require((event["index"], event["phase"], event["signal"], event["expected"], event["actual"])
            == (2, "after", "b", 255, 1), event)
    for req, hot in [(shared, initial), (split, edited), (shared, restored)]:
        plain = dict(req)
        del plain["incremental"]
        cold, = short_session(cmd, [plain])
        require(hot["ok"] and cold["ok"] and hot["trace"] == cold["trace"]
                and hot["artifacts"] == cold["artifacts"], "hardware or replay changed")
        require(set(hot["artifacts"]) == set(common["emit"]), "missing mapped artifact")
        require(hot["trace"][-1]["checked"] == 7, "short trace")
    first = initial["edit"]["fragments"]
    second = edited["edit"]["fragments"]
    require(first["instances"] == {"TraceTop": 1, "TraceLane$STEP$1": 2}, first)
    require(second["reason"] == "parameter" and second["reused"] == ["TraceLane$STEP$1"]
            and Counter(second["compiled"]) == Counter(["TraceTop", "TraceLane$STEP$3"]), second)
    require(restored["edit"]["plan"] == "undo" and restored["trace"] == initial["trace"],
            "project check or mismatch evicted the undo point")
    return dict(artifacts=common["emit"], checked=report["checked"],
                after_values=report["after_values"], fault=event, split=second)


def acquisition(root, exe, engine):
    """Cross-check both the feedback and resident paths against the ordinal queue."""
    root.mkdir()
    copyfile(EXPERIMENTS.parent / "examples/storage/async_fifo.xum", root / "async_fifo.xum")
    cmd = sandbox(exe, root)
    script = (feedback.HERE / "acquire.xumb").read_text()
    report = feedback.bench(root, cmd, ["async_fifo.xum"], engine, script, script=True)
    # Flip bit 0 in the actual enqueued item. The FIFO and ticket monitors
    # must observe the error on the destination handoff, not on presentation.
    path = root / "async_fifo.xum"
    good = path.read_text()
    path.write_text(feedback.edit(good, "valid_in, data_in)", "valid_in, data_in ^ 1)"))
    failure = feedback.bench(root, cmd, [path.name], engine, script, "failed", script=True)
    first = failure["first"]
    require((first["tick"], first["accepted_at"], first["expected"], first["actual"])
            == (73, 32, [11], [10]), first)
    path.write_text(good)
    expected = feedback.acquisition()
    rows = [dict(inputs=pins, expect=after) for pins, _, after in expected]
    write_inputs(root, "all", rows)
    # Score the actual handoff on t=73 before the falling edge by sampling
    # the preceding stable level (ready and data have not changed).
    require(rows[72]["expect"]["data_out"] == 11 and rows[73]["inputs"]["ready_out"] == 1,
            "first delivery not offered")
    bad = list(rows)
    bad[72] = rows[72] | {"expect": rows[72]["expect"] | {"data_out": 10}}
    write_inputs(root, "bad", bad)
    req = dict(version=1, top="async_fifo.xum", engine=engine, events="all", incremental=True)
    initial, fault, restored = short_session(cmd, [req, req | {"events": "bad"}, req], 1)
    observations(rows, initial, True, None, engine)
    observations(bad, fault, True, (73, "data_out", 10, 11), engine)
    require(restored["trace"] == initial["trace"] and restored["edit"]["plan"] == "current",
            "stale feedback state")
    for (pins, before, after), event, actual in zip(expected, report["trace"], initial["trace"][:-1],
                                                   strict=True):
        require(pins == event["inputs"] and after == event["after"] == actual["after"]
                and (before is None or before == event["before"]), ("acquisition", event["step"]))
    score = report["scores"]["samples"]
    require(score == dict(accepted=7, delivered=6, cancelled=1, pending=0), score)
    return dict(events=len(rows), score=score, wrong_handoff_tick=first["tick"],
                first_bad_event=fault["diagnostic"]["event"]["index"])


def history_window(root, exe, engine):
    copytree(EXPERIMENTS / "stage111/design", root)
    rows = list(history())
    require(len(rows) == 16384, "history count")

    def swap(value):
        return (value & ~3) | ((value & 1) << 1) | ((value & 2) >> 1)

    # Permute stimulus and both expected phases. The 32 lanes advance independently.
    swapped = [{field: {pin: v if pin == "rst" else swap(v) for pin, v in values.items()}
                for field, values in row.items()} for row in rows]
    expected = {"usual": rows, "swapped": swapped}
    for path, sequence in expected.items():
        write_inputs(root, path, sequence)
    edited = change(root, "hold_bit.xum", "en ? din : value", "!en ? value : din")
    low = "cat(slice(data, W - 1, 2), cat(bit_at(data, 0), bit_at(data, 1)))"
    faulty = change(root, "history.xum", "bit_at(data, lane)", f"bit_at({low}, lane)")
    base = dict(top="history.xum", libs=["hold_bit.xum"], sim="usual")
    cases = [("base", {}), ("stimulus", dict(sim="swapped")), ("leaf", edited),
             ("fault", faulty), ("restore", {})]
    return check(root, exe, engine, base, cases, expected, {"history": 1, "hold_bit": 1024},
                 "hold_bit", set(), (33, "delayed", 1, 2))


def telemetry(root, exe, engine):
    copytree(EXPERIMENTS / "stage102/stream/design", root)
    expected, counts = {}, {}
    for name, accepted, delivered in [("usual", 3376, 3344), ("extra", 3366, 3334)]:
        stats = {}
        rows = [dict(inputs=pins, expect=values) for pins, values in
                generate(64, 16, 8192, extra=name == "extra", stats=stats)]
        require(len(rows) == 24576 and stats["simultaneous"] > 0
                and stats["clear_with_peer_stopped"] > 0, stats)
        totals = {key: stats[key + "_a"] + stats[key + "_b"]
                  for key in ("accepted", "delivered", "cancelled")}
        require(totals == dict(accepted=accepted, delivered=delivered, cancelled=32), totals)
        counts[name] = totals
        write_inputs(root, name, rows)
        expected[name] = rows
    edited = change(root, "wire/framing/escape_byte.xum", "(octet == 126)",
                    "(octet == 126) | (octet == 17)")
    faulty = change(root, "wire/framing/encoder.xum", "let transfer = visible & ready",
                    "let transfer = visible")
    base = dict(top="monitor.xum", library_roots=["sensor", "wire", "link"],
                params=dict(BINS=64, D=16, TAG=8), events="usual")
    cases = [("base", {}), ("leaf", dict(edited, events="extra")), ("fault", faulty),
             ("restore", {})]
    capture = {"telemetry$capture$$sampler$BINS$64$D$16$T$8": 2,
               "telemetry$capture$$bucket$T$8": 128, "transit$queue$$crossing$W$32$D$16": 2}
    leaf = "framing$codec$$escape_byte"
    instances = {**capture, "monitor": 1, "framing$codec$$encoder$T$8": 1, leaf: 1}
    result = check(root, exe, engine, base, cases, expected, instances, leaf, set(capture),
                   (29, "last_tx", 0, 1))
    return dict(transactions=counts, requests=result)


def readback(job, reference_case, trace):
    writes, scans = {}, {}
    stalls = final = accepted = 0
    for i, (pins, _, _) in enumerate(reference_case.rows, 1):
        before = trace[i-1]["before"]
        if pins["rst"]:
            accepted = 0
            continue
        accepted += pins["valid_in"] & before["ready_in"]
        if before["valid_out"]:
            if pins["ready_out"]:
                addr = before["write_addr"]
                require(addr not in writes, f"duplicate write at {i}")
                writes[addr] = before["write_data"]
                if before["last"]:
                    final = i
            elif before["last"]:
                stalls += 1
        if before["finished"]:
            scans[pins["scan"]] = before["read_data"]
    require(accepted == 60500 and stalls == 7 and final == 66034, (accepted, stalls, final))
    require(list(writes) == list(range(275)) and writes == scans, "N5 write/read coverage")
    actual = [[project.signed_lane(scans[r // job.rows * job.n + c], r % job.rows)
               for c in range(job.n)] for r in range(job.m)]
    require(actual == reference_case.result, "N5 unfolded result differs")
    image = workloads.check_image(actual)
    require(image == {"bytes": 24576, "crc32": "3d870ff3"}, image)
    return dict(accepted=accepted, stalls=stalls, final_write=final, scans=len(scans),
                writes=len(writes), coordinates=job.m*job.n, image=image)


def tensor(root, exe, engine):
    job = reference.JOBS["n5"]
    case = reference.trace(job)
    require(len(case.rows) == 66309, "N5 schedule length")
    project.prepare(root, exe, job)
    rows = [dict(inputs=pins, expect=after, **({"before": before} if before is not None else {}))
            for pins, after, before in case.rows]
    write_inputs(root, "usual", rows)
    # Independent implementation of the same signed full-width product.
    edited = change(root, "grid/tensor/product.xum", "let pair = smul(a, b)", """let zero: uint[8] = 0
    let left = bit_at(a, 7) ? b : zero
    let right = bit_at(b, 7) ? a : zero
    let pair = umul(a, b) -% cat(left +% right, zero)""")
    faulty = change(root, "engine.xum", "(final_word & take)", "final_word")
    base = dict(top="engine.xum", library_roots=["grid", "spill", "stdlib"],
                params=job.params, sim="usual")
    cases = [("base", {}), ("leaf", edited), ("fault", faulty), ("restore", {})]
    leaf = "tensor$compute$$product"
    independent = {"tensor$results$$image$B$8$U$1$D$275": 1,
                   "tensor$results$$bank$D$275$U$1": 8, "std$queues$$delay$W$122$N$4": 1}
    instances = {**independent, "engine": 1, "tensor$compute$$mac": 56, leaf: 56,
                 "tensor$compute$$column$R$8": 7, "tensor$compute$$panel$R$8$C$7$HR$4$HC$4": 1}
    return check(root, exe, engine, base, cases, {"usual": rows}, instances, leaf,
                 set(independent), (66027, "finished", 0, 1),
                 lambda trace: readback(job, case, trace))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--out", required=True, type=new_report)
    parser.add_argument("--orc", action="store_true")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    engine = "orc" if args.orc else "interpreter"
    verify_n5()
    result = dict(engine=engine, nvdla=REV)
    with TemporaryDirectory() as temp:
        for case in (configurations, acquisition, history_window, telemetry, tensor):
            result[case.__name__] = case(Path(temp) / case.__name__, exe, engine)
            print(engine, case.__name__, "passed", flush=True)
    save_report(args.out, json.dumps(result, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
