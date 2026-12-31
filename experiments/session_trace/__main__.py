"""Measure identical Fifo2 requests with buffered and trace-first V1 replies."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns


def digest(data):
    return sha256(data).hexdigest()


def compare(buffered, live):
    # Only the top-level position of the trace may change. Preserve the complete
    # encoded trace and every other byte, including the newline framing.
    header, sep, trace = buffered.rpartition(b',"trace":')
    if (not sep or not header.startswith(b'{"artifacts":') or not trace.endswith(b']}\n')
            or buffered.count(b'\n') != 1):
        raise ValueError("not one complete legacy reply")
    if live != b'{"trace":' + trace[:-2] + b',' + header[1:] + b'}\n':
        raise ValueError("trace or session metadata changed")
    return trace[:-2]


def write_stimulus(path, count):
    pattern = [json.dumps({"inputs": {"rst": 0, "valid_in": int(i % 5 != 0),
                                      "ready_out": int(i % 3 != 0), "data_in": i}},
                          separators=(",", ":"))+"\n" for i in range(256)]
    with path.open("w") as output:
        output.write(pattern[0].replace('"rst":0', '"rst":1'))
        for i in range(1, count):
            output.write(pattern[i % len(pattern)])


def run(compiler, req, work):
    stats, reply = work / "time", work / "reply"
    line = json.dumps(req).encode() + b'\n'
    with reply.open("wb") as out:
        start = perf_counter_ns()
        subprocess.run(["/usr/bin/time", "-f", "%M", "-o", stats, compiler, "--session-v1"],
                       stdout=out, input=line, check=True, timeout=120)
        ns = perf_counter_ns() - start
    return {"wall_ns": ns, "rss_kib": int(stats.read_text())}, reply.read_bytes()


def measure(args, work):
    if args.samples < 1 or args.rounds < 1:
        raise ValueError("positive sample and pair counts required")
    stim = work / "rows.jsonl"
    write_stimulus(stim, args.samples)
    req = {"version": 1, "top": "examples/fifo2/next.xum", "sim": str(stim)}
    if args.orc:
        req["engine"] = "orc"
    _, frozen = run(args.baseline, req, work)
    expected = json.loads(frozen)
    if not expected["ok"] or len(expected["trace"]) != args.samples + 1:
        raise ValueError("incomplete baseline")
    del expected
    cli = subprocess.check_output([args.compiler, req["top"], "--sim", stim, "--batch-size", "256",
                                   *(["--engine", "orc"] if args.orc else [])], timeout=120)
    rows = b"[" + cli.removesuffix(b"\n").replace(b"\n", b",") + b"]"
    pairs = []
    for i in range(args.rounds):
        pair = {}
        for mode in (["buffered", "stream"] if i % 2 == 0 else ["stream", "buffered"]):
            settings = dict(req, stream_trace=True) if mode == "stream" else req
            pair[mode], data = run(args.compiler, settings, work)
            if mode == "buffered":
                if data != frozen:
                    raise ValueError("default response changed")
            elif compare(frozen, data) != rows:
                raise ValueError("streamed observations differ from CLI")
        pairs.append(pair)
    return dict(samples=args.samples, engine="orc" if args.orc else "interpreter",
                baseline=digest(args.baseline.read_bytes()), compiler=digest(args.compiler.read_bytes()),
                input_bytes=stim.stat().st_size, input_sha256=digest(stim.read_bytes()),
                output_bytes=len(frozen), output_sha256=digest(frozen), pairs=pairs)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    p.add_argument("--baseline", type=Path, required=True)
    p.add_argument("--samples", type=int, default=131072)
    p.add_argument("--rounds", type=int, default=7)
    p.add_argument("--orc", action="store_true")
    p.add_argument("--json", type=Path, required=True)
    args = p.parse_args()
    with TemporaryDirectory() as work:
        report = measure(args, Path(work))
    args.json.write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    for mode in ("buffered", "stream"):
        for metric in ("wall_ns", "rss_kib"):
            values = sorted(pair[mode][metric] for pair in report["pairs"])
            print(mode, metric, "P50/P95", values[(len(values)-1)//2], values[(95*len(values)-1)//100])


if __name__ == "__main__":
    main()
