"""Verify two independent users of a paired-input buffer and a locked arbiter."""
from experiments.holdout import submitted
import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, compare, require
from experiments.stage92.delay import Case
from experiments.stage92.delay.__main__ import hardware, interpreted
from experiments.stage108hold.device import mapped
from .oracle import SHAPES, ports, trace

HERE = Path(__file__).resolve().parent
TRIAL = HERE.parent / "stage117/lib"
STD = HERE.parents[1] / "stdlib"
START = HERE / "edit/scheduler.xum"
FAULTS = {
    "pop_unselected": ("ready_out = feed.ready_a", "ready_out = post.ready_in", 13, "ra"),
    "skip_backpressure": ("ready_out = post.ready_in", "ready_out = 1", 8, "rc"),
    "wrong_origin": ("cat(feed.source_b,", "cat(!feed.source_b,", 8, "first_word"),
    "swapped_receipts": ("ready_out = take", "ready_out = cat(bit_at(take, 0), bit_at(take, 1))", 58, "visible"),
}


def account(rows, actual, a, b):
    # Reconstruct identity using public handshakes only. One source is tagged
    # by a registered pair's A input; direct records carry C's arrival number.
    ids = set()
    pending = [{} for _ in range(2)]
    delivered = [0, 0]
    cancelled = [0, 0]
    halves = {}
    for (inputs, _), raw in zip(rows[::2], actual[::2], strict=True):
        pins = {k: int(v, 2) for k, v in raw.items()}
        if inputs["rst"]:
            halves.clear()
            for i, reader in enumerate(pending):
                cancelled[i] += len(reader)
                reader.clear()
            continue
        for i, name in enumerate(("first_word", "other_word")):
            valid = (pins["visible"] >> i) & 1
            reader = pending[i]
            require(valid == bool(reader), ("missing or extra", i))
            if valid and (inputs["take"] >> i) & 1:
                code = pins[name] >> b
                require(reader.pop(code, None) == pins[name], ("bad receipt", i, code))
                delivered[i] += 1
        if pins["queued"]:
            if pins["second"]:
                require(inputs["vc"] and pins["rc"], "unaccepted direct word")
                payload = (1 << (a+b)) | inputs["c"]
            else:
                payload = (halves.pop("a") << b) | halves.pop("b")
            code = payload >> b
            require(code not in ids and not any(pending), ("duplicate or lost", code))
            ids.add(code)
            for reader in pending:
                reader[code] = payload
        for x in ("a", "b"):
            if inputs["v"+x] and pins["r"+x]:
                require(x not in halves, "replaced an unpaired sample")
                halves[x] = inputs[x]
    require(not any(pending) and not halves, "records outstanding")
    require(all(n+c == len(ids) for n, c in zip(delivered, cancelled)), "copies unaccounted")
    return dict(unique=len(ids), delivered=delivered, cancelled=cancelled)


def unmask(work, mode):
    # Local control: the downstream 'show' still masks the final data. These
    # modified leaves are not substitutes when invalid payloads are observed.
    root = copytree(TRIAL, work / "local")
    for name, before, after in (
            ("join", "valid ? cat(saved_a, saved_b) : 0", "cat(saved_a, saved_b)"),
            ("merge", "valid ? (choose_b ? data_b : data_a) : 0", "choose_b ? data_b : data_a")):
        if name == "merge" and mode == "join":
            continue
        path = root / "trial" / (name + ".xum")
        original = path.read_text()
        require(original.count(before) == 1, name)
        path.write_text(original.replace(before, after))
    return root


def check(exe, top, arm, a, b, fault=None, *, numbered=False, mask=None):
    station = top == "station"
    using = arm == "library"
    if station:
        src = HERE / "station" / ("using.xum" if using else "direct.xum")
    elif arm == "initial":
        src = START
    else:
        src = submitted(HERE / "answers") / arm / "1/scheduler.xum"
    inputs, outputs = ports(top, a, b)
    rows, counts = trace(top, a, b, numbered=numbered)
    text = src.read_text()
    args = [exe, top+".xum", "-P", f"A={a}", "-P", f"B={b}"]
    if station:
        args += ["--library-root", STD]
    # Both joins of the same specialization in scheduler produce one notice, not two.
    notices = int(station and a + b + 1 not in (1, 8, 14, 17))
    if using:
        notices += int((a, b) not in ((1, 1), (3, 5), (8, 8), (9, 5), (65, 64)))
        notices += int(a + b not in (1, 3, 8, 17, 129))
    job = Case(f"{top}-{arm}-{a}-{b}", top, text, inputs, outputs,
               {"A": a, "B": b}, rows, counts, notices)
    with TemporaryDirectory() as temp:
        work = Path(temp)
        if using:
            args += ["--library-root", unmask(work, mask) if mask else TRIAL]
        source = work / (top+".xum")
        if fault:
            old, new, event, pin = FAULTS[fault]
            require(text.count(old) == 1, old)
            source.write_text(text.replace(old, new))
        else:
            source.write_text(text)
        observed = interpreted(work, args, job)
        differences = compare(rows, observed)
        if fault or arm == "initial":
            require(differences, (fault, arm))
            n = min(v["first"] for v in differences.values())
            require(n > 2, ("unexpected cold failure", fault))
            first = {k: v for k, v in differences.items() if v["first"] == n}
            if fault:
                require(n == event and pin in first, (fault, first))
                source.write_text(text)
                require(not compare(rows, interpreted(work, args, job)), fault)
            return dict(cycle=(n+1)//2, phase="after" if n % 2 == 0 else "before", pins=first)
        require(not differences, (job.name, differences))
        cost = hardware(work, args, job)
        result = dict(widths=[a, b], counts=counts, notices=notices, costs=cost)
        if numbered:
            result["receipts"] = account(rows, observed, a, b)
        if (a, b) == (3, 5):
            result["hx8k"] = mapped(work, job)
        return result


def score(exe, arm):
    original = START.read_text()
    body = (submitted(HERE / "answers") / arm / "1/scheduler.xum").read_text()
    require(original.split("    sync")[0] in body and body.count("module ") == 1, arm)
    if arm == "library":
        require(body.count("flow.join[") == 2 and body.count("flow.merge[") == 1, arm)
    else:
        require("import " not in body, arm)
    changes = SequenceMatcher(None, original.splitlines(), body.splitlines()).get_opcodes()
    added = sum(b-a for op, _, _, a, b in changes if op != "equal")
    deleted = sum(b-a for op, a, b, _, _ in changes if op != "equal")
    timing = json.loads((HERE / "answers/times.json").read_text())[arm]
    seconds = (timing["end"] - timing["start"]) / 1e9
    require(0 < seconds < 900, timing)
    return dict(seconds=seconds, added=added, deleted=deleted,
                runs=[check(exe, "scheduler", arm, a, b) for a, b in SHAPES])


def run(exe):
    with TemporaryDirectory() as folder:
        source = Path(folder) / "station.xum"
        source.write_text((HERE / "station/direct.xum").read_text().replace("issue", "send"))
        error = call(source.parent, exe, source.name, "--library-root", STD, "--emit", "ir", fails=True)
        require("E_NAME" in error and "send" in error, error)
    return dict(first_direct_error=error,
                scheduler_start=check(exe, "scheduler", "initial", 5, 3),
                faults={f: check(exe, "station", "library", 3, 5, f) for f in FAULTS},
                scheduler={arm: score(exe, arm) for arm in ("plain", "library")},
                station={arm: [check(exe, "station", arm, a, b) for a, b in SHAPES]
                         for arm in ("plain", "library")},
                numbered=check(exe, "station", "library", 9, 5, numbered=True),
                unmasked={mask: check(exe, "scheduler", "library", 3, 5, mask=mask)
                          for mask in ("join", "both")})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    compiler = parser.parse_args().compiler.resolve(strict=True)
    print(json.dumps(run(compiler), indent=2))
