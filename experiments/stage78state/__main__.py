"""Replay the explicit state contract and retain the original scheduling failure."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from shutil import which
import subprocess
from tempfile import TemporaryDirectory

from . import hardware, oracle

HERE = Path(__file__).resolve().parent
SOURCES = ("Pair.xdl", "NegBank.xdl")
REJECT = {
    "implicit": ("Pair.xdl", "", "", "Pair.xdl:10:16: E_TARGET:"),
    "domain": ("Pair.xdl", "next captured = journal.value", "next captured = previous", "Pair.xdl:15:25: E_CDC:"),
    "binding": ("Pair.xdl", "n = falling(nclk)", "n = rising(nclk)", "Pair.xdl:13:38: E_CLOCK:"),
    "registered": ("NegBank.xdl", "read_now(cells, addr)", "read_old(cells, addr, we)", "NegBank.xdl:8:13: E_RAM:"),
}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def encode(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False)


def save_case(work, rows, expected):
    with (work/"inputs.jsonl").open("w") as stream, (work/"expected.jsonl").open("w") as checked:
        for (_, pin), state in zip(rows, expected, strict=True):
            stream.write(encode(dict(inputs=pin))+"\n")
            want = {k: int(v, 2) if "x" not in v else None for k, v in state.items()}
            checked.write(encode(dict(inputs=pin, expect=want))+"\n")
    (work/"oracle.json").write_text(encode(expected)+"\n")


def invoke(work, binary, *args, failure=None):
    cmd = [binary, "Pair.xdl", "--lib", "NegBank.xdl", *args]
    result = subprocess.run(cmd, cwd=work, text=True, capture_output=True, timeout=15)
    if failure:
        if result.returncode != 1 or result.stdout or not result.stderr.startswith(failure):
            raise ValueError(f"{failure} expected: {result.returncode} {result.stderr[:300]}")
        return result.stderr.strip()
    if result.returncode or result.stderr or not result.stdout:
        raise ValueError(f"{cmd} failed: {result.returncode} {result.stderr[:300]}")
    return result.stdout


def observe(work, binary, expected, check):
    source = "expected.jsonl" if check else "inputs.jsonl"
    text = invoke(work, binary, "--events", source, "--known-bits")
    lines = list(map(json.loads, text.splitlines()))
    summary = dict(status="ok", engine="interpreter", checked=len(expected) if check else 0, events=len(expected))
    if lines.pop() != summary or len(lines) != len(expected):
        raise ValueError("incomplete events")
    outputs = []
    for i, line in enumerate(lines, 1):
        if line.keys() != {"event", "after"} or line["event"] != i or set(line["after"]) != set(oracle.OUTPUTS):
            raise ValueError(f"invalid output envelope at event {i}")
        state = {}
        for pin, data in line["after"].items():
            mask, bits = data["known"], data["value"]
            if (data.keys() != {"known", "value"} or type(mask) is not int or type(bits) is not int
                    or not 0 <= mask <= oracle.FULL or bits < 0 or bits & ~mask):
                raise ValueError(f"invalid known bits at event {i}, pin {pin}")
            state[pin] = "".join(str(bits >> j & 1) if mask >> j & 1 else "x" for j in reversed(range(9)))
        outputs.append(state)
    diff = hardware.first(expected, outputs)
    if check and diff:
        raise ValueError(diff)
    return text, diff


def replace(work, source, before, after):
    file = work/source
    original = file.read_text()
    if before:
        if original.count(before) != 1:
            raise ValueError(f"unexpected target {before}")
        file.write_text(original.replace(before, after))
    return original


def faults(work, binary, rows, states, clean):
    rejected, wrong = {}, {}
    for label, (source, before, after, prefix) in REJECT.items():
        original = replace(work, source, before, after)
        args = ("--sim", "inputs.jsonl") if label == "implicit" else ("--emit", "ir")
        rejected[label] = invoke(work, binary, *args, failure=prefix)
        (work/source).write_text(original)
    for label, file, old, new, event, name, bad in [
        ("forward", "Pair.xdl", "read_old(prior", "read_new(prior", 5, "old_q", "1xxxx0101"),
        ("mask", "NegBank.xdl", ", we, mask)", ", we)", 17, "now_q", "100010100"),
    ]:
        original = replace(work, file, old, new)
        _, diff = observe(work, binary, states, False)
        design = invoke(work, binary, "--emit", "sv")
        observed, _ = hardware.run(work, "sv", design, rows)
        if (diff != dict(event=event, pin=name, expected=states[event-1][name], observed=bad)
                or diff != hardware.first(states, observed)):
            raise ValueError(f"missed {label}: {diff}")
        wrong[label] = diff
        (work/file).write_text(original)
    if observe(work, binary, states, True)[0] != clean:
        raise ValueError("replay after repair differs")
    return dict(rejected=rejected, wrong=wrong, restored=True)


def case(work, binary, rows, event):
    work.mkdir()
    for name in SOURCES:
        (work/name).write_bytes((HERE/name).read_bytes())
    states, counts = oracle.reference(rows)
    save_case(work, rows, states)
    clean, _ = observe(work, binary, states, True)
    (work/"actual.jsonl").write_text(clean)
    report = dict(events=len(rows), counts=counts,
                  data={f: digest(work/f) for f in ("inputs.jsonl", "expected.jsonl", "oracle.json", "actual.jsonl")})
    if event == 24:
        report.update(faults(work, binary, rows, states, clean))
    for mode in ("atomic", "delta", "early"):
        (work/f"tb_{mode}.v").write_text(hardware.bench(rows, mode))
    report["hardware"] = {}
    for fmt in hardware.FORMATS:
        design = invoke(work, binary, "--emit", fmt)
        (work/f"Pair.{fmt}").write_text(design)
        measures = hardware.matrix(work, fmt, design, rows, states, event)
        report["hardware"][fmt] = dict(design=digest(work/f"Pair.{fmt}"), runs=measures)
    return report


def run(work, binary):
    if any(work.iterdir()):
        raise ValueError("expected empty output directory")
    tools = {}
    for name, flag in (("yosys", "-V"), ("iverilog", "-V"), ("vvp", "-V")):
        path = Path(which(name)).resolve(strict=True)
        out = subprocess.check_output([path, flag], stderr=subprocess.STDOUT, text=True, timeout=15)
        tools[name] = dict(sha256=digest(path), version=out.splitlines()[0])
    result = dict(compiler=digest(binary), tools=tools, sources={f: digest(HERE/f) for f in SOURCES},
                  full=case(work/"full", binary, oracle.schedule(), 24),
                  reduced=case(work/"reduced", binary, oracle.edge_only(), 9))
    if digest(binary) != result["compiler"]:
        raise ValueError("changed executable during validation")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as root:
        work = args.out or Path(root)
        work.mkdir(exist_ok=True, parents=True)
        data = run(work, args.compiler.resolve(strict=True))
        (work/"results.json").write_text(json.dumps(data, indent=2, sort_keys=True)+"\n")
        if args.compare and data != json.loads((HERE/"results.json").read_text()):
            raise ValueError("different state evidence or tool identities")
        print("61 + 9 events, four outputs, four expected diagnostics, two observed source faults")
        print("Same-assignment reset race reproduced for both translated RTLIL formats")
        print("Delta scheduling matched all traces and exposed all four missing reset gates")


if __name__ == "__main__":
    main()
