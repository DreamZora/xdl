"""Ring optical reader: exhaustively pack each mounted detector into two bits."""
from ..stage13.cases import Case

FIRST = (2, "pixels", 16, 4)
ERROR = {False: "E_RANGE", True: "E_DUP"}


def spec(edited):
    pads = [5, 0, 1, 2, 3] if edited else [4, 5, 0, 2, 3]
    present = 47 if edited else 61
    rows = []
    for value in range(4096):
        pixels = sum((((value >> pad) & 1) + 2 * ((value >> (pad+6)) & 1)) << (2*index)
                     for index, pad in enumerate(pads))
        rows.append((dict(levels=value & 63, glare=value >> 6), dict(enable=present, pixels=pixels)))
    sites = {f"tap$gen${pad}": "lane" for pad in pads}
    return Case("ring", {}, dict(levels=6, glare=6), dict(enable=6, pixels=10), rows), sites


def edits(plain):
    live = ("[1,0,1,1,1,1]", "[1,1,1,1,0,1]")
    pins = "[4,5,0,2,3]"
    if plain:
        return ([live, (pins, "[5,0,1,2,3]")], [(pins, "[5,0,2,3,4]")], [(pins, "[4,5,0,2,4]")])
    return ([live, ("SEAM = 4", "SEAM = 5")], [("SEAM = 4", "SEAM = 5")],
            [("SEAM = 4", "SEAM = 7")])
