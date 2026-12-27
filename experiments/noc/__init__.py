"""Nonuniform three-source, three-destination single-flit network."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DESIGN = ROOT / "examples/noc"
GRAPH = {"Fabric": dict(pair="Merge", core="Merge", zero="Slot", transit="Slot", one="Slot", two="Slot"),
         "Merge": {}, "Slot": {}}
TARGETS = ("sv", "v", "rtlil", "gates")


class Fabric:
    top = name = "Fabric"
    ports = (dict(rst=1, offers=3, a=12, b=12, c=12, ready=3),
             dict(present=3, item0=12, item1=12, item2=12, taken=3))


# Each edit is applied to a new copy. Compare the ordered output pins of PLAN.md.
FAULTS = {
    "fixed": ("Merge", "next prefer_right = push ? left : prefer_right",
              "next prefer_right = 0", (2, "after", "taken", 2, 1)),
    "neighbor": ("Fabric", "let east = bit_at", "let east = !bit_at",
                 (4, "after", "present", 4, 2)),
    "tail": ("Fabric", "offer = transit.active & east,", "offer = 0,",
             (4, "after", "present", 4, 0)),
    "alias": ("Fabric", "item2 = two.packet", "item2 = one.packet",
              (4, "after", "item2", 0xa33, 0)),
    "advance": ("Fabric", "ready = bit_at(ready, 2)", "ready = bit_at(ready, 1)",
                (5, "after", "present", 7, 3)),
}
