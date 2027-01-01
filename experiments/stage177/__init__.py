"""Independent public stimuli and VCD oracle for the native Xumi wave command."""
import argparse
import json
import subprocess
from pathlib import Path

from experiments.evidence import ROOT, read_bytes
from experiments.evidence_output import new_report, save_report

BASE = "2006bbf611ee7723cc9726d88fe56b2218eee9e78e02ef5fb9eb57fb9b7be6ef"
TOP, LEAF = "Capture.xum", "frame_mark.xum"
PATTERN = [7, 3, 3, 0, 0, 3, 2, 7, 1, 0, 3] + [3] * 30 + list(range(4)) * 30
OUTPUTS = ("mark_a", "mark_b")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def arguments(description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--out", required=True, type=new_report)
    args = parser.parse_args()
    args.compiler = args.compiler.resolve(strict=True)
    return args


def publish(args, data):
    rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    version = subprocess.check_output([args.compiler, "--version"], text=True).strip()
    report = dict(checkout=rev, fixtures=BASE, compiler=str(args.compiler), version=version, **data)
    save_report(args.out, json.dumps(report, ensure_ascii=False, indent=2) + "\n")


def fixture(work, relative):
    path = Path("experiments") / relative
    content = (ROOT / path).read_bytes()
    require(content == read_bytes(BASE, path), f"fixture changed since {BASE}: {path}")
    (work / path.name).write_bytes(content)


def prepare(work):
    for filename in (TOP, LEAF, "tb.v"):
        fixture(work, f"stage99/wave/{filename}")
    (work / "inputs.mem").write_text("".join(f"{word:03b}\n" for word in PATTERN))


def reference(periods, faulty=False, repeat=1):
    """Count accepted transfers since reset; a row is one explicit clock level."""
    count = [0, 0]
    pulse = [None, None]
    for word in PATTERN * repeat:
        reset, a, b = word >> 2, (word >> 1) & 1, word & 1
        for clock in (0, 1):
            pins = dict(clk=clock, rst=reset, valid_a=a, valid_b=b)
            local = {}
            for i, (side, valid, period) in enumerate(zip(("left", "right"), (a, b), periods, strict=True)):
                if clock:
                    was_last = count[i] % period == period - 1
                    count[i] = 0 if reset else count[i] + valid
                    completed = valid and count[i] % period == 0
                    pulse[i] = int(not reset and (was_last if faulty else completed))
                position = count[i] % period
                lane = dict(valid=valid, pulse=pulse[i], position=position,
                            last=int(position == period - 1))
                local.update({f"{side}.{k}": v for k, v in lane.items()})
            outputs = dict(zip(OUTPUTS, pulse, strict=True))
            state = {f"Capture.{k}": v for k, v in (pins | outputs | local).items()}
            yield dict(inputs=pins, expect=outputs), state


def arguments_for(periods):
    a, b = periods
    return [TOP, "--lib", LEAF, "-P", f"A={a}", "-P", f"B={b}"]


def probes(paths):
    return [arg for path in paths for arg in ("--probe", path)]


def write_rows(work, events, name="events.jsonl"):
    with (work / name).open("w") as stream:
        for row in events:
            print(json.dumps(row, separators=(",", ":")), file=stream)


def vcd(path):
    """Read this test's scalar/vector changes. Icarus can alias several ports."""
    scopes, declarations, values, frames = [], {}, {}, {}
    tick = None
    with path.open() as lines:
        for line in lines:
            fields = line.split()
            if not fields:
                continue
            if fields[0] == "$scope":
                scopes.append(fields[2].removeprefix("\\"))
            elif fields[0] == "$upscope":
                scopes.pop()
            elif fields[0] == "$var":
                name = ".".join([*scopes, fields[4].removeprefix("\\")])
                require(name not in declarations, ("duplicate VCD name", name))
                declarations[name] = fields[3], int(fields[2])
            elif fields[0] == "$enddefinitions":
                break
        else:
            raise ValueError("incomplete VCD header")
        for raw in lines:
            line = raw.strip()
            if line.startswith("#"):
                stamp = int(line[1:])
                if tick is not None:
                    require(stamp > tick, ("non-monotonic VCD", tick, stamp))
                    frames[tick] = values.copy()
                tick = stamp
            elif line and not line.startswith("$"):
                bits, code = line[1:].split() if line[0] in "bB" else (line[0], line[1:])
                require(set(bits.lower()) <= set("01xz"), ("bad VCD data", line))
                values[code] = bits.lower()
    require(tick is not None, "VCD missing all samples")
    frames[tick] = values
    return declarations, frames


def bits_at(frame, identity):
    code, width = identity
    bits = frame[code]
    require(0 < len(bits) <= width, ("invalid VCD width", identity, bits))
    return bits.rjust(width, bits[0] if bits[0] in "xz" else "0")


def indexed(path, names, first, last):
    index = json.loads(path.with_suffix(".vcd.json").read_text())
    signals = index["signals"]
    ids = {s["path"]: (s["id"], s["width"]) for s in signals}
    require(len(names) == len(ids) == len(signals) and set(names) == ids.keys(), ids)
    declarations, frames = vcd(path)
    require(sorted(ids.values()) == sorted(declarations.values()), (ids, declarations))
    for name in ids:
        if "[" not in name:
            require(declarations[name] == ids[name], (name, declarations[name], ids[name]))
    require(list(frames) == list(range(2 * (first - 1), 2 * last)),
            ("incomplete native window", first, last, len(frames)))
    return [{n: bits_at(frame, entry) for n, entry in ids.items()} for frame in frames.values()]


def compare(frame, expected, position):
    for name, value in expected.items():
        bits = frame[name]
        require(set(bits) <= {"0", "1"} and int(bits, 2) == value, (position, name, bits, value))
