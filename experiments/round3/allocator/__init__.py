"""Round 3 holdout 1. Independent task, oracle and fault positions."""
from pathlib import Path

ROOT = Path(__file__).parent
SOURCE = ROOT / "Allocator.xdl"


class Case:
    name = top = "Allocator"
    ports = (
        dict(rst=1, issue=2, retire=2, slot_a=2, slot_b=2, id_a=3, id_b=3,
             tag_a=4, tag_b=4, mask_a=4, mask_b=4),
        dict(issued=2, freed=2, held=7, tokens=8),
    )


# Pin order is part of the first-difference contract.
FAULTS = {
    "block_reissue": ("!used_a | (drop_a & (slot_a == ra))", "!used_a",
                      (3, "after", "issued", "11", "10")),
    "forward_new": ("read_old(notes_a", "read_new(notes_a",
                    (3, "after", "tokens", "1010x1x1", "10101000")),
    "other_source": ("slot_b, tag_b, get_b", "slot_b, tag_a, get_b",
                     (3, "after", "tokens", "1010x1x1", "0101x1x1")),
    "lost_bit": ("get_a, mask_a)", "get_a, mask_a == 5 ? 4 : mask_a)",
                 (3, "after", "tokens", "1010x1x1", "1010x1xx")),
    "alias": ("!bit_at(id_a, 2) & was_a", "was_a",
              (4, "after", "freed", "00", "01")),
    "tail": ("(slot_b < 3) & ", "",
             (5, "after", "issued", "01", "11")),
}
