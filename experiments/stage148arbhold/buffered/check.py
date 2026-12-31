"""Check the spectroscopy holdout with a per-sensor scoreboard."""

import argparse
import collections
import json
from pathlib import Path
from random import Random
import re
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
FORMATS = {3: (11, (0, 1, 2)), 4: (13, (2, 0, 3, 1))}


def stimulus(n):
    full = (1 << n) - 1
    # Public: three arrivals (first two can be grouped), one stall, drain.
    yield 1, full, full, 1
    yield 0, 1, full, 0
    yield 0, full - 1, 2, 1
    yield 0, 0, full, 1
    yield 0, 0, full, 0
    yield 0, 0, full, 1
    yield 0, 0, full, 0

    # All prior occupancies and arrivals, with and without consumer credit.
    for occupied in range(full + 1):
        for arrivals in range(full + 1):
            for credit in (0, 1):
                yield 1, full, full, 1
                yield 0, occupied, full, 0
                yield 0, arrivals, full, credit
                yield 0, full, full, 1
                yield 0, 0, full, 1
    for _ in range(16):
        yield 0, full, full, 1
    rng = Random(148_071)
    for tick in range(512):
        yield int(tick % 61 == 0), rng.randrange(full + 1), rng.randrange(full + 1), rng.getrandbits(1)


def replay(n):
    width, order = FORMATS[n]
    queues = [collections.deque() for _ in order]
    pending = 0
    data = [0] * n
    stats = collections.Counter()
    balance = [0] * n
    rows = []
    for t, (rst, arrivals, permit, consume) in enumerate(stimulus(n)):
        for i in range(n):
            if not pending & (1 << i):
                data[i] = ((t + 1) * 293 + 177 * i) % (1 << width)
        offers = pending | arrivals
        inputs = dict(rst=rst, isolate=rst, offers=offers, permit=permit, consume=consume,
                      readings=sum(x << (i * width) for i, x in enumerate(data)))

        def observe():
            visible = bool(not rst and all(queues))
            frame = sum(queues[i][0] << (j * width) for j, i in enumerate(order)) if visible else 0
            ready = 0
            for i, queue in enumerate(queues):
                if not rst and (not queue or (visible and consume)):
                    ready |= permit & (1 << i)
            return dict(ready=ready, receipts=ready & offers, visible=int(visible), frame=frame)

        before = observe()
        if rst:
            for i, queue in enumerate(queues):
                balance[i] -= len(queue)
                stats["cancelled"] += len(queue)
                queue.clear()
            pending = 0
        else:
            grants = before["receipts"]
            if before["visible"] and consume:
                stats["frames"] += 1
                if grants == (1 << n) - 1:
                    stats["full_swap"] += 1
                elif grants:
                    stats["part_swap"] += 1
                for i, queue in enumerate(queues):
                    queue.popleft()
                    balance[i] -= 1
            elif before["visible"]:
                stats["stall"] += 1
            pending = offers ^ grants
            for i, queue in enumerate(queues):
                if grants & (1 << i):
                    assert not queue
                    queue.append(data[i])
                    stats["accepted"] += 1
                    balance[i] += 1
        row = dict(inputs=inputs, expect=observe())
        if t:
            row["before"] = before
        rows.append(row)
    assert all(stats[x] for x in ("cancelled", "full_swap", "part_swap", "stall"))
    assert all(len(q) == b for q, b in zip(queues, balance))
    stats["held"] = sum(balance)
    return rows, dict(stats)


def run(work, *args):
    proc = subprocess.run(args, cwd=work, text=True, capture_output=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"{args}: {proc.returncode} {proc.stderr} {proc.stdout[-1024:]}")
    return proc.stdout


def bench(work, rows, n):
    bits = FORMATS[n][0] * n
    output_bits = 2 * n + bits + 1

    def pack(out):
        return (((out["ready"] << n | out["receipts"]) << 1 | out["visible"]) << bits) | out["frame"]

    with (work / "ports.hex").open("w") as f:
        for row in rows:
            p = row["inputs"]
            pins = ((p["rst"] << n | p["offers"]) << n | p["permit"]) << bits | p["readings"]
            pins = pins << 1 | p["consume"]
            before = pack(row.get("before", row["expect"]))
            f.write(f"{(((pins << output_bits) | before) << output_bits) | pack(row['expect']):x}\n")
    (work / "bench.v").write_text(f"""module bench;
    reg clk, rst, consume;
    reg [{n-1}:0] offers, permit;
    reg [{bits-1}:0] readings;
    wire [{n-1}:0] ready, receipts;
    wire visible;
    wire [{bits-1}:0] frame;
    wire [{output_bits-1}:0] actual = {{ready, receipts, visible, frame}};
    reg [{output_bits-1}:0] prior, post;
    reg [{3 * output_bits}:0] rows[0:{len(rows)-1}];
    integer i;
    spectrum dut(.clk(clk), .rst(rst), .isolate(rst), .offers(offers), .permit(permit),
        .readings(readings), .consume(consume), .ready(ready), .receipts(receipts),
        .visible(visible), .frame(frame));
    initial begin
        $readmemh("ports.hex", rows);
        clk = 0;
        for (i = 0; i < {len(rows)}; i = i + 1) begin
            {{rst, offers, permit, readings, consume, prior, post}} = rows[i];
            #1;
            if (actual !== prior) $fatal(1,"before %0d got %h want %h",i+1,actual,prior);
            clk = 1;
            #1;
            if (actual !== post) $fatal(1,"after %0d got %h want %h",i+1,actual,post);
            clk = 0;
        end
        $display("matched %0d",i);
    end
endmodule
""")


def replay_hardware(work, mode, design, samples):
    run(work, "iverilog", mode, "-tnull", "-s", "spectrum", design)
    run(work, "iverilog", mode, "-o", "sim", "-s", "bench", design, "bench.v")
    output = run(work, "vvp", "sim")
    assert output.strip() == f"matched {samples}", output
    return samples


def hardware(work, cli, rows, n):
    bench(work, rows, n)
    results = {}
    for fmt in ("sv", "v", "rtlil", "gates"):
        design = "design." + fmt
        run(work, *cli, "--emit", fmt, "-o", design)
        mode = "-g2012" if fmt == "sv" else "-g2005"
        if fmt in ("rtlil", "gates"):
            read = f"read_rtlil {design}"
            run(work, "yosys", "-p", f"{read}; hierarchy -check -top spectrum; check -assert; "
                                      "write_verilog -noattr net.v")
            design = "net.v"
        else:
            reader = "read_verilog -sv" if fmt == "sv" else "read_verilog"
            read = f"{reader} {design}"
        raw = replay_hardware(work, mode, design, len(rows))
        script = f"{read}; hierarchy -check -top spectrum; design -save original; "
        script += "synth -top spectrum -flatten -noabc; check -assert; write_verilog -noattr post.v; "
        script += "design -load original; synth -top spectrum -flatten -lut 4; "
        script += "check -assert; ltp -noff; write_json mapped.json"
        report = run(work, "yosys", "-Q", "-p", script)
        post = replay_hardware(work, "-g2005", "post.v", len(rows))
        depth = int(re.search(r"Longest topological path in spectrum \(length=(\d+)\)", report)[1])
        cells = json.loads((work / "mapped.json").read_text())["modules"]["spectrum"]["cells"]
        counts = collections.Counter(cell["type"] for cell in cells.values())
        ff = sum(v for k, v in counts.items() if "DFF" in k)
        assert ff == (FORMATS[n][0] + 1) * n, counts
        results[fmt] = dict(raw=raw, post=post, ff=ff, lut4=counts["$lut"], levels=depth)
    return results


def simulate(work, cli, rows, engine):
    output = run(work, *cli, "--sim", "trace.jsonl", "--engine", engine)
    result = json.loads(output.splitlines()[-1])
    assert result == dict(engine=engine, samples=len(rows), checked=len(rows), status="ok"), result


def check_join(work, cli, n):
    ir = json.loads(run(work, *cli, "--emit", "ir"))
    top = ir["definitions"]["spectrum"]
    assert not any(s["role"] == "register" for s in top["signals"].values())
    (instance,) = top["instances"].values()
    join = ir["definitions"][instance["definition"]]
    assert join["module"].endswith("$$join_many") and join["parameters"]["N"] == n
    layout = join["signals"]["held"]["layout"]
    assert layout["shape"] == [n] and layout["element"] == f"uint[{FORMATS[n][0]}]"

    def sources(idx):
        node = top["nodes"][idx]
        if node["op"] == "ref":
            signal = top["signals"][node["signal"]]
            return sources(signal["bind"]) if "bind" in signal else {node["signal"]}
        return set().union(*(sources(i) for i in node["args"]))

    for port, source in (("src_data", "readings"), ("src_valid", "offers"),
                         ("src_valid", "permit"), ("dst_ready", "consume")):
        assert source in sources(instance["inputs"][port]), port
    for port, source in (("ready", "src_ready"), ("receipts", "src_ready"),
                         ("visible", "dst_valid"), ("frame", "dst_data")):
        assert instance["outputs"][source] in sources(top["signals"][port]["drive"]), port
    return join["module"]


def faults(work, cli, n, join):
    src = (work / "spectrum.xum").read_text()
    wrong = f"cat(slice(accepted, {n-1}, 2), cat(bit_at(accepted, 0), bit_at(accepted, 1)))"
    tests = [("drive receipts = accepted", "drive receipts = " + wrong, "receipts")]
    if join:
        tests.extend([("capture.dst.data", "Lanes.zero", "frame"),
                      ("capture.src.ready", "0", "ready"),
                      ("capture.dst.valid", "0", "visible")])
    errors = {}
    for old, new, signal in tests:
        assert src.count(old) == 1
        (work / "fault.xum").write_text(src.replace(old, new))
        proc = subprocess.run([cli[0], "fault.xum", *cli[2:], "--sim", "trace.jsonl"],
                              cwd=work, text=True, capture_output=True, timeout=60)
        assert proc.returncode and "E_MISMATCH" in proc.stderr, proc.stderr
        diff = proc.stderr.split("E_MISMATCH: ")[1].split(" inputs=")[0]
        assert f"signal={signal} " in diff, diff
        errors[signal] = diff
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("jit", type=Path)
    parser.add_argument("--std", action="store_true")
    parser.add_argument("--library-root", type=Path)
    parser.add_argument("cases", nargs="*", default=["plain", "component", "edit_plain", "edit_component"])
    args = parser.parse_intermixed_args()
    root = args.library_root or Path("stdlib" if args.std else "experiments/stage148arb/lib")
    for name in args.cases:
        n = 4 if name.startswith("edit_") else 3
        rows, coverage = replay(n)
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            src = (HERE / name / "spectrum.xum").read_text()
            if args.std:
                src = src.replace("import trial.arb", "import std.stream as arb")
            (work / "spectrum.xum").write_text(src)
            cli = [args.xumi.resolve(), "spectrum.xum", "--library-root", root.resolve()]
            vectors = "".join(json.dumps(row) + "\n" for row in rows)
            (work / "trace.jsonl").write_text(vectors)
            simulate(work, cli, rows, "interpreter")
            simulate(work, [args.jit.resolve(), *cli[1:]], rows, "orc")
            outputs = hardware(work, cli, rows, n)
            join = check_join(work, cli, n) if name.endswith("component") else None
            errors = faults(work, cli, n, join)
            print(json.dumps(dict(case=name, samples=len(rows), coverage=coverage,
                                  outputs=outputs, join=join, faults=errors), ensure_ascii=False))


if __name__ == "__main__":
    main()
