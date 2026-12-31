"""Independent checks at the output of the original device memory, not the bypass."""
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.coverage import require
from ..evidence import read_json
from ..stage66replay import bits, packed

HERE = Path(__file__).resolve().parent
CASE = "512_manual_sv"
ARCHIVE_REVISION = "286225abac991ef2817a716873f118eec7a768ebc7a8c9adf4d4726db0813d60"


def load(path):
    return json.loads(path.read_bytes())


def old(suite):
    return read_json(ARCHIVE_REVISION, f"experiments/{suite}/results.json")


def raw_read(rows, writes, trace, recovered):
    """Non-initialized array before packing vs. checked zero INIT after packing.

    'writes' comes from an independent receive-edge ledger. An old-data read
    samples the word before a simultaneous write, even when a bypass is active.
    """
    memory = {}
    before = 0
    raw = first = None
    differences = unknown = reads = 0
    for n, (row, line, chip) in enumerate(zip(rows, trace.splitlines(), recovered.splitlines(),
                                             strict=True), 1):
        pins = row["inputs"]
        if not before and pins["rx_clk"] and pins["read_en"]:
            address = pins["address"]
            raw = memory.get(address)
            reads += 1
            if raw is None:
                first = first or dict(event=n, address=address)
                unknown += 1
        before = pins["rx_clk"]
        if n in writes:
            address, sample = writes[n]
            memory[address] = packed(sample)
        # RDATA occupies the last 16 bits. All other fields, including both
        # clocks, write pins, outputs and the complete first cycle, must agree.
        require(line[:-16] == chip[:-16], f"external or RAM control mismatch at {n}")
        require(line[-16:] == bits(raw, 16), f"unpacked read differs at {n}")
        configured = 0 if raw is None and reads else raw
        require(chip[-16:] == bits(configured, 16), f"configured read differs at {n}")
        differences += line != chip
    return dict(first=first, distinct_words=len(memory), reads=reads, unwritten_reads=unknown,
                raw_differences=differences, trace=sha256(trace.encode()).hexdigest())


def audit(data, compiler, *, version=None, exact=True):
    """Check coverage against the older independent trials and the selected compiler."""
    require(data["compiler"] == compiler, "different compiler")
    if version is not None:
        require(data["version"] == "xdl " + version, "different version")
    require(data["device"] == "hx1k-tq144" and data["dialect"] == "verilog-2005"
            and data["tools"] == old("stage39b")["tools"], "device or toolchain")
    ram = data["masked"]
    ref = old("stage52ram")["cases"][CASE]
    require(ram["layout"] == ref["layout"] and ram["faults"] == ref["faults"]
            and ram["extra"] == ref["extra"] and ram["hx"] == ref["hx"], "masked RAM coverage")
    require(ram["cold"] == old("stage53io")["cases"][CASE]["extra"]["verilog-2005"]
            and ram["cold"]["trace"] == ram["restored"] == ref["extra"]["expected"], "pin replay")
    dual = data["dual"]
    require(dual["physical"] == old("stage68hard") and dual["interpreter"] ==
            old("stage64ram")["interpreter"], "incomplete dual-clock coverage")
    require(dual["restored"] == dual["physical"]["runs"]["normal"]["trace_sha256"],
            "failed write recovery")
    for view, kind in (("mapped", "SB_RAM40_4K"), ("routed", "SB_IO")):
        row = dual[view]
        active = row["active"]
        require(active["SB_RAM40_4K"] == 1 and row["disabled"] == kind, "missing model control")
        if view == "routed":
            require(active["SB_IO"] == 65 and active["SB_GB"] == 3 and active["ICESTORM_RAM"] == 1,
                    "pin, clock or block count")
        require(row["raw"]["distinct_words"] == 256 and row["raw"]["reads"] == 2586
                and row["raw"]["unwritten_reads"] == 202 and row["raw"]["raw_differences"] == 2708
                and row["raw"]["first"]["event"] == 118, "raw RAM behavior")
    require(dual["mapped"]["raw"] == dual["routed"]["raw"], "different RAM waveforms")
    if exact:
        reference = old("verified_ram")
        require(data == dict(reference, compiler=compiler, version=data["version"]),
                "changed compiler-independent evidence")
