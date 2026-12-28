"""nextpnr --pre-place script. Bind only the internal logic sites of this mapping."""
import json

with open("sites.json") as stream:
    sites = json.load(stream)
logic = {name: cell for name, cell in ctx.cells if cell.type == "ICESTORM_LC"}  # noqa: F821
if logic.keys() != sites.keys() or len(set(sites.values())) != len(sites):
    raise ValueError("mismatched packed cells or duplicate sites")
for name, cell in logic.items():
    cell.setAttr("BEL", sites[name])
