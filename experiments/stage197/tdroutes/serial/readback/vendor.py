"""Compare the explicit MI low projection to an actual TD transfer. No target PNL."""
import json
from pathlib import Path

from anonymous import Readback, payload
from frames import check, parse
from machine import ZERO, run


def main():
    arch = json.loads(Path("/architecture.json").read_bytes())
    image = b"".join(parse(Path("/control.bit").read_bytes(), "yadan_monitor"))
    low = Readback(arch, image, projection=False)
    original = Readback(arch, payload(Path("/image.bit").read_bytes()))
    check(low.used == original.used and low.roots == original.roots and
          low.functions == original.functions, "window mismatch")
    table, = [s["table"] for s in arch["resources"] if s["table"]]
    changes = {p for p in original.used if original.bit(p) != low.bit(p)}
    check(changes == set(table) and len(changes) == 16 and list(low.constants.values()) == [ZERO],
          "control is not the low table")
    first = run(low.registers, low.functions, first_only=True)
    check(first["tick"] == 109757 and first["actual"] == 0, "low control")
    report = low.result()
    report.update(changes=len(changes), first=first, outside_ones=sum(b.bit_count() for b in image)-report["ones"])
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
