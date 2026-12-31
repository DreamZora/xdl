"""Single-site replacements in PipeCore32. One-based samples include all resets."""
from ...rv32.contract import BASE

# Each expectation is (global sample, phase, output pin, expected, observed).
CASES = {
    "miss_x5": ("we = writeback_en,", "we = writeback_en & (dec.rd != 5),",
                (7, "after", "rd_data", 10, 0)),
    "no_redirect": ("predict ? (successor != fallthrough)", "predict ? 0",
                    (11, "after", "fetch", 1, 0)),
    "wrong_store": ("store_data = rhs", "store_data = lhs",
                    (28, "after", "wdata", 100, 4096)),
    "retire_twice": ("drive retire = wb", "drive retire = wb | (held & arbitrate)",
                     (70, "after", "retire", 0, 1)),
    "change_held": ("held ? offered_pc", "held ? ip", (79, "after", "addr", BASE+16, BASE+20)),
    "take_old_error": ("discard ? Phase.Offer : rsp_error ? Phase.Enter",
                       "rsp_error ? Phase.Enter : discard ? Phase.Offer",
                       (144, "after", "req_valid", 1, 0)),
    "odd_jalr": ("alu.y & 4294967294", "alu.y", (183, "after", "next_pc", BASE+16, BASE+17)),
    "raw_load": ("load ? lane.load", "load ? result", (213, "after", "rd_data", 0xFFFFFFF8, 0xF8C0FFEE)),
    "past_rom": ("in_rom & (slice(ip, 9, 2) != 255)", "in_rom", (307, "after", "req_valid", 0, 1)),
    "outside_rom": ("in_rom & (slice(ip, 9, 2) != 255)", "(slice(ip, 9, 2) != 255)",
                    (310, "after", "req_valid", 0, 1)),
    "drop_successor": ("predict ? (successor != fallthrough)", "predict ? taken",
                       (318, "after", "addr", BASE+20, BASE+16)),
}
FAULTS = {name: ("PipeCore32.xum", *case) for name, case in CASES.items()}
