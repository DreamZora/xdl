"""Host-only oracle for isolated native comparisons and mapped hardware replay."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.rtl_map.audit import require
from experiments.stage7d.engine_errors import observations
from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate
from experiments.stage113.synth.oracle import axes

HERE = Path(__file__).resolve().parent
AXIS = HERE.parents[1] / "stage113/synth/axis"
WRITES = "wvalid&ready:waddr,wdata"


def writer(rows, variant):
    """Consume one queued command on ready; only successful writes change the sink."""
    inputs = dict(clk=1, rst=1, valid=1, address=8, data=8, ready=1)
    outputs = dict(can_post=1, wvalid=1, waddr=8, wdata=8, error_code=2, last_written=8)
    queue, result, landed = [], [], []
    last = 0

    def pins(ready):
        address, data = queue[0] if queue else (0, 0)
        fault = {0: 2 if variant == "fault" else 1, 255: 2}.get(address, 0)
        issued = bool(queue and not fault)
        return dict(can_post=int(not queue or ready), wvalid=int(issued),
                    waddr=address if issued else 0, wdata=data if issued else 0,
                    error_code=fault if queue and ready else 0, last_written=last)

    for n, stimulus in enumerate(rows, 1):
        p = stimulus["inputs"]
        ready = p["ready"]
        row = dict(inputs=p)
        if n > 1:
            row["before"] = pins(ready)
        if p["rst"]:
            queue.clear()
            last = 0
        else:
            if queue and ready:
                address, data = queue.pop()
                if 1 <= address <= 254:
                    last = data
                    landed.append((n, address, data))
            if p["valid"] and (not queue or variant == "stall"):
                queue[:] = [(p["address"], p["address" if variant == "miswired" else "data"])]
        row["expect"] = pins(ready)
        result.append(row)
    require(not queue, "undrained writer")
    return ("writer", inputs, outputs, result), landed


def jsonl(path, rows):
    path.write_text("".join(json.dumps(x) + "\n" for x in rows))


def hardware(compiler, run, root, name, case, *libs):
    top, inputs, outputs, rows = case
    command = [name + ".xum", *libs]
    jsonl(root / "expected.jsonl", rows)
    trace = list(map(json.loads, run(*command, "--sim", "expected.jsonl").splitlines()))
    require(trace.pop() == dict(samples=len(rows), checked=len(rows), status="ok", engine="interpreter")
            and trace == observations(rows), name)
    cmd = [compiler, *(root / p if p.endswith(".xum") else p for p in command)]
    costs = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "bench.v").write_text(testbench(inputs, outputs, top, rows))
        (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], inputs)) + "\n" for r in rows))
        want = [pack(r[k], outputs) for r in rows for k in ("before", "expect") if k in r]
        for fmt in FORMATS:
            costs[fmt], sources = gate_cost(work, cmd, top, fmt, inputs, outputs)
            for source in sources:
                lines = simulate(work, source, top)
                for i, (got, expected) in enumerate(zip(lines, want, strict=True), 1):
                    require(got.split() == expected, (name, fmt, source, i, got, expected))
    return costs


def prepare(root):
    for name in ("writes.jsonl", "writer.xum", "miswired.xum"):
        shutil.copyfile(HERE / name, root / name)
    for name in ("old.xum", "new.xum", "sample_word.xum"):
        shutil.copyfile(AXIS / name, root / name)
    original = (root / "writer.xum").read_text()
    edits = dict(reorder=("!full | ready", "ready | !full"),
                 fault=("== 0) ? 1", "== 0) ? 2"),
                 stall=("advance & valid", "valid"))
    for name, (before, after) in edits.items():
        require(original.count(before) == 1, before)
        (root / f"{name}.xum").write_text(original.replace(before, after))
    rows = list(map(json.loads, (root / "writes.jsonl").read_text().splitlines()))
    # Duplicate both levels, not edges. The reset edge cancels an offered write.
    jsonl(root / "events.jsonl", (dict(inputs=r["inputs"] | dict(clk=c)) for r in rows for c in (0, 0, 1, 1)))
    cases = {name: writer(rows, name) for name in ("writer", "miswired", *edits)}
    require(cases["writer"][1] == [(6, 4, 169), (11, 9, 9), (12, 10, 31), (13, 13, 13)], cases)
    require(cases["miswired"][1] == [(6, 4, 4), (11, 9, 9), (12, 10, 10), (13, 13, 13)], cases)
    require(cases["stall"][1] == cases["writer"][1][1:], cases)
    motors = dict(old=axes(8, False), new=axes(8, True))
    return cases, motors


def check_raw(result, old, new):
    for sample, phase in (("before", "before"), ("expect", "after")):
        total = 0
        changes = []
        for n, (a, b) in enumerate(zip(old, new, strict=True), 1):
            require(a["inputs"] == b["inputs"], n)
            for pin in sorted(a.get(sample, {})):
                total += 1
                left, right = a[sample][pin], b[sample][pin]
                if left != right:
                    changes.append(dict(index=n, phase=phase, signal=pin,
                                        old=left, new=right, inputs=a["inputs"]))
        section = result[phase]
        require(section["compared"] == total and section["differences"] == len(changes), section)
        require(section["status"] == ("different" if changes else "matching"), section)
        first = section["first_difference"]
        if changes:
            require(changes[0].items() <= first.items(), (changes[0], first))
        else:
            require(first is None, first)


def check_writes(run, cases):
    base, landed = cases["writer"]
    reports = {}
    for variant, (case, writes) in cases.items():
        args = ("diff", "writer.xum", variant + ".xum", "--transaction", WRITES, "--json")
        raw = json.loads(run(*args, "--sim", "writes.jsonl", "--state", "held"))
        require(raw["format"] == "xumi-diff-v1" and raw["changed"] == (variant != "writer"), raw)
        require(raw["new"]["metrics"]["register_bits"] == 25, variant)
        result = raw["behavior"]
        check_raw(result, base[-1], case[-1])
        require(result["engine"] == "interpreter" and result["rows"] == len(base[-1]), result)
        events = json.loads(run(*args, "--events", "events.jsonl", "--clock", "clk"))["behavior"]
        require(events["rows"] == 4 * len(base[-1]), events)
        for b, first_write in ((result, 6), (events, 23)):
            channel, = b["transactions"]
            require((channel["channel"], channel["old"], channel["new"], channel["shifted"]) ==
                    (WRITES, len(landed), len(writes), 0), channel)
            if variant == "stall":
                require(channel["status"] == "unmatched" and channel["unmatched_old"] == 1
                        and channel["first_unmatched"]["reason"] == "reset"
                        and channel["first_unmatched"]["index"] == first_write
                        and channel["compared"] == 3 and not channel["differences"], channel)
            elif variant == "miswired":
                first = channel["first_difference"]
                require(channel["differences"] == 2 and first["old_index"] == first["new_index"] == first_write
                        and first["old"] == dict(waddr=4, wdata=169)
                        and first["new"] == dict(waddr=4, wdata=4), first)
            else:
                require(channel["status"] == "matching" and channel["compared"] == 4, channel)
        if variant == "miswired":
            diff = result["first_difference"]
            require(diff["kind"] == "state" and diff["index"] == 2 and diff["phase"] == "after"
                    and diff["signal"] == "held" and diff["old"] == 27 and diff["new"] == 0, diff)
            require(diff["new_source"]["path"] == "writer.held"
                    and diff["new_source"]["source"] == "miswired.xum", diff)
        reports[variant] = dict(writes=writes, transactions=result["transactions"][0]["status"],
                                first_after=result["after"]["first_difference"])
    return reports


def check_axes(run, root, motors):
    old, new = motors["old"][-1], motors["new"][-1]
    # Feed independent expectations for OLD. Only active edges within the same reset interval pair.
    jsonl(root / "axes.jsonl", old)
    report = json.loads(run("diff", "old.xum", "new.xum", "--lib", "sample_word.xum", "--sim", "axes.jsonl",
                            "--delay", "pan_cmd=1", "--transaction", "execute:pan_cmd,tilt_cmd",
                            "--state", "horizontal.held", "--json"))
    b = report["behavior"]
    check_raw(b, old, new)
    aligned = [(a["expect"]["pan_cmd"], z["expect"]["pan_cmd"]) for a, z in zip(old, new[1:])
               if not a["inputs"]["rst"] and not z["inputs"]["rst"]]
    require(all(x == y for x, y in aligned), aligned)
    lag = b["delays"]["pan_cmd"]
    require(lag["compared"] == len(aligned) and lag["status"] == "matching" and lag["tail"] == 3, lag)
    require(b["checked_old"] == len(old) and b["state"]["status"] == "matching", b)
    transfers = [(n, x["before"], y["before"]) for n, (x, y) in enumerate(zip(old, new, strict=True), 1)
                 if not x["inputs"]["rst"] and x["before"]["execute"]]
    tx, = b["transactions"]
    wrong = [(n, x, y) for n, x, y in transfers if x != y]
    require(tx["compared"] == len(transfers) and tx["differences"] == len(wrong)
            and tx["first_difference"]["old_index"] == wrong[0][0], tx)
    return dict(aligned=len(aligned), accepted=len(transfers), wrong=len(wrong),
                first_after=b["after"]["first_difference"])


def capture(compiler, root, bundle_dir):
    # Only capture needs a writable directory. No repository, shell or Python is mounted.
    args = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv"]
    for name in RUNTIME:
        lib = Path("/lib/x86_64-linux-gnu") / name
        dest = "/lib64" if name.startswith("ld-") else "/lib/x86_64-linux-gnu"
        args.extend(["--ro-bind", lib.resolve(strict=True), f"{dest}/{name}"])
    args.extend(["--ro-bind", compiler, "/xumi", "--ro-bind", root, "/project",
                 "--bind", bundle_dir, "/capture", "--chdir", "/project",
                 "/xumi", "diff", "writer.xum", "miswired.xum", "--sim", "writes.jsonl",
                 "--observe", "last_written", "--transaction", WRITES,
                 "--capture", "/capture/case.json", "--json"])
    result = subprocess.run(args, capture_output=True, check=True, timeout=60)
    return json.loads(result.stdout)["behavior"]


def recovery(compiler, root, run):
    with TemporaryDirectory() as scratch:
        saved = capture(compiler, root, scratch)
        replay = isolated_run(scratch, compiler)
        offline = json.loads(replay("diff", "--replay-bundle", "case.json", "--json"))["behavior"]
        require(offline.pop("reproduced") and offline == saved, offline)
        shutil.copyfile(Path(scratch) / "case.json", root / "case.json")
    require(saved["first_difference"]["index"] == 6, saved)
    args = ("--replay-bundle", "case.json", "--json")
    baseline = root / "writer.xum"
    baseline.write_text("// edited baseline\n" + baseline.read_text())
    run("diff", "writer.xum", "reorder.xum", *args, error="E_STALE")
    shutil.copyfile(HERE / "writer.xum", baseline)
    repaired = json.loads(run("diff", "writer.xum", "reorder.xum", *args))["behavior"]
    require(repaired["baseline_verified"] and not repaired["different"] and repaired["rows"] == 14
            and repaired["transactions"][0]["compared"] == 4, repaired)
    return dict(offline_first=saved["first_difference"]["index"], recovered_rows=repaired["rows"])


def check(compiler):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        run = isolated_run(root, compiler)
        cases, motors = prepare(root)
        results = dict(writer=check_writes(run, cases), axes=check_axes(run, root, motors),
                       recovery=recovery(compiler, root, run))
        costs = {name: hardware(compiler, run, root, name, case) for name, (case, _) in cases.items()}
        for name, case in motors.items():
            costs[name] = hardware(compiler, run, root, name, case, "--lib", "sample_word.xum")
        return dict(**results, generic_synthesis=costs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    print(json.dumps(check(parser.parse_args().compiler.resolve(strict=True)), indent=2, sort_keys=True))
