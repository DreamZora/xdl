"""Source-level faults. A tool error, unreadable value or later difference fails."""
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage5.runner import edit
from ..stage7a.runner import invoke, success
from ..stage8b.system_hw.bench import replay
from .hardware import vectors
from .project import materialize, INPUTS, OUTPUTS
from .runner import simulate

QUEUE, TOP, BACK = "TileQueue", "Conv", "Writeback"
MUTATIONS = {
    "stale_weight": (QUEUE, "write wt0(fill, b, w0)", "write wt0(fill, b, w0 & (depth_index != 8))"),
    "missing_k": (TOP, "let first_k = k_block == 0",
                  "let first_k = (k_block == 0) | (k_block == 1)"),
    "early_capture": (TOP, "inst r3 = Accumulate(clk = clk, rst = rst, update = settled",
                      "inst r3 = Accumulate(clk = clk, rst = rst, update = core.done"),
    "tail_k": (QUEUE, "let a_last = short_k ? 0 : a3", "let a_last = a3"),
    "tail_m": (QUEUE, "block >= 16", "block >= 18"),
    "tail_n": (QUEUE, "bit_at(block, 0) ? (b_in & 255)", "bit_at(block, 0) ? b_in"),
    "overwrite": (BACK, "next held = publish ? tile : held",
                  "next held = (publish | (full & !ready_out)) ? tile : held"),
    "no_reservation": (TOP, "!busy & (!final_k | !back.valid_out)", "!busy"),
    "late_address": (BACK, "drive out_addr = full ? addr : 0",
                     "drive out_addr = final_word ? 175 : full ? addr : 0"),
    "early_finish": (BACK, "complete | (final_word & ready_out)", "complete | final_word"),
}


def inject(work, binary, name, rows):
    cmd = materialize(work, binary)
    module, old, new = MUTATIONS[name]
    path = work / f"{module}.xdl"
    original = path.read_text()
    path.write_text(edit(original, old, new))
    _, first = simulate(work, cmd, rows)
    if not first:
        raise ValueError(f"missed {name}")
    line = original[:original.index(old)].count("\n") + 1
    return cmd, dict(first, file=path.name, line=line)


# One mixed-sign layer, including the long stall and end-of-frame stall.
# Tuple: sample (one-based), next uncommitted product ID, first unequal pin.
FIRST = {
    "stale_weight": (39, 2, "b_tile"),
    "missing_k": (38, 1, "partial"),
    "early_capture": (38, 1, "partial"),
    "tail_k": (107, 6, "a_tile"),
    "tail_m": (1980, 112, "a_tile"),
    "tail_n": (124, 7, "b_tile"),
    "overwrite": (125, 7, "out_sum"),
    "no_reservation": (226, 13, "ready_in"),
    "late_address": (2223, 126, "out_addr"),
    "early_finish": (2224, 126, "finished"),
}


def check(binary, name, rows):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        cmd, fault = inject(work, binary, name, rows)
        sample, tag, pin = FIRST[name]
        if (fault["phase"] != "after" or (fault["sample"], fault["tag"], fault["pin"])
                != (sample, tag, pin)):
            raise ValueError(f"{name}: unexpected first difference {fault}")
        width = OUTPUTS[pin]
        expected = f"{fault['expected']:0{width}b}"
        actual = f"{fault['actual']:0{width}b}"
        message = f"sample {sample} after: {pin}={actual} expected {expected}"
        rtl = work / "input.sv"
        rtl.write_text(success(invoke(work, cmd, "--emit", "sv")))
        try:
            replay(rtl, vectors(INPUTS, OUTPUTS, rows[:sample]))
        except ValueError as error:
            if str(error) != message:
                raise ValueError(f"{name}: incorrect RTL mismatch {error}") from error
        else:
            raise ValueError(f"SV missed {name}")
        if pin in ("partial", "a_tile", "b_tile"):
            diff = fault["expected"] ^ fault["actual"]
            index = ((diff & -diff).bit_length()-1) // (width//16)
            fault["element"] = [index // 4, index % 4]
            fault["tile_mnk"] = [tag//14, tag//7 % 2, tag % 7]
        return fault
