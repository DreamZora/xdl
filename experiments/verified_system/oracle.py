"""Independent firmware schedule, bus requests and expected pin levels."""
import json
from pathlib import Path

from ..evidence import read_bytes
from ..stage33b.audit import require


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CORE = ("Core32", "Alu32", "Decode32", "Imm32", "Lane32", "RegFile")
LIBS = [HERE / "Fabric.xum", ROOT / "examples/mcu/ApbGpio.xum",
        *(ROOT / f"examples/rv32/{name}.xum" for name in CORE)]
SOURCES = [HERE / name for name in ("Board.xum", "boot.S", "board.pcf", "bench.v")] + LIBS
REHEARSAL = "6c48ab739b10e0502672c9f85bfdf2b98e645bd1c1bb7eae84ea2267bd9159ee"
RELEASE_INPUTS = "1957cad31394064f90c2968fe8abe0d636b05ca2d76ca396f3c9989ef9bdbd69"
BASE = 0x80000000
IO = 0x40000000
CONSTANT = 0x609BA7D4
SCRATCH = 0x3542E79C
SWITCHES = (0x25, 0xB6)
# Pinned RV32I .text words, little-endian. Require a byte-exact assembler result.
CODE = (
    0x800000B7, 0x40000137, 0x3FC0A183, 0x00312023, 0x00412203, 0x3800A283,
    0x0042C333, 0x3E60AE23, 0x3E408EA3, 0x3E309F23, 0x3FC0A383, 0x00300413,
    0x00738393, 0xFFF40413, 0xFE041CE3, 0x00712023, 0x00012483, 0x3E90AC23,
    0x3F80A503, 0x00100073,
)
OUTPUTS = dict(request=1, instruction=1, store=1, response=1, retire=1,
               select_io=1, enable_io=1, addr=32, lanes=4, payload=32, status=3, leds=8)


def sources(revision):
    """Keep the firmware, pins, bench and all modules in one source tree."""
    if revision is None:
        return {f.name: f.read_bytes() for f in SOURCES}
    archived = [f.with_suffix(".xdl") if f.suffix == ".xum" else f for f in SOURCES]
    return {f.name: read_bytes(revision, f.relative_to(ROOT)) for f in archived}


def memory(bad=False):
    words = [(0xBF123477 * i + 0x1234) & 0xffffffff for i in range(256)]
    words[:len(CODE)] = CODE
    words[224] = CONSTANT ^ int(bad)
    words[255] = SCRATCH
    return words


def levels(**values):
    require(set(values) <= OUTPUTS.keys(), "unexpected output name")
    return {key: values.get(key, 0) for key in OUTPUTS}


def run_boot(switches, retained, bad):
    # Manual architectural execution of boot.S. State changes follow the bus
    # acceptance/APB access edges, not any internal signal or RTL observation.
    gpio = 0
    constant = CONSTANT ^ int(bad)
    merged = ((retained & 0xffff) << 16) | (switches << 8) | ((constant ^ switches) & 255)
    result = (merged + 21) & 0xffffffff
    # instruction index -> bus address, write strobe (0 for loads), bus data
    ops = {
        2: (BASE + 1020, 0, retained),
        3: (IO, 15, retained),
        4: (IO + 4, 0, switches),
        5: (BASE + 896, 0, constant),
        7: (BASE + 1020, 15, constant ^ switches),
        8: (BASE + 1021, 2, switches << 8),
        9: (BASE + 1022, 12, (retained & 0xffff) << 16),
        10: (BASE + 1020, 0, merged),
        15: (IO, 15, result),
        16: (IO, 0, result),
        17: (BASE + 1016, 15, result),
        18: (BASE + 1016, 0, result),
    }
    pins = []
    for i in [*range(12), *([12, 13, 14] * 3), *range(15, 20)]:
        pins.extend((levels(request=1, instruction=1, addr=BASE + 4*i, lanes=15, leds=gpio),
                     levels(response=1, payload=CODE[i], leds=gpio),
                     levels(leds=gpio), levels(leds=gpio)))
        if i in ops:
            addr, mask, value = ops[i]
            io = int(addr in (IO, IO + 4))
            pins.extend((levels(request=1, store=int(bool(mask)), addr=addr, lanes=mask or 15,
                                select_io=io, payload=value if mask else 0, leds=gpio),
                         levels(response=1, select_io=io, enable_io=io,
                                payload=0 if mask else value, leds=gpio)))
            if io and mask:
                gpio = value & 255
        if i == 19:
            pins.extend([levels(status=7, leds=gpio)] * 3)
        else:
            pins.append(levels(retire=1, leds=gpio))
    return pins, merged


def vectors(bad=False):
    retained = SCRATCH
    before = None
    for switches in SWITCHES:
        states, retained = run_boot(switches, retained, bad)
        for i, after in enumerate(states):
            row = dict(inputs=dict(switches=switches, rst=int(i == 0)), expect=after)
            if before is not None:
                row["before"] = before
            yield row
            before = after


def stimulus(work, bad=False):
    entries = list(vectors(bad))
    (work / "boot.hex").write_text("".join(f"{v:08x}\n" for v in memory(bad)))
    (work / "checks.jsonl").write_text("".join(json.dumps(v, sort_keys=True)+"\n" for v in entries))
    (work / "stimulus.txt").write_text("".join(
        f"{v['inputs']['rst']} {v['inputs']['switches']}\n" for v in entries))


def trace(bad=False):
    return [(i, phase, row[name]) for i, row in enumerate(vectors(bad), 1)
            for phase, name in (("P", "before"), ("S", "expect")) if name in row]
