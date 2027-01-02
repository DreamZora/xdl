"""Use routed user endpoints, never the expected configuration, to specify a LUT pass."""
from pathlib import Path
import json
import re

from frames import check
from readback import reject
import pins
import predict
import projection
import sites
from workloads import truth


def statements(pnl, locate, offsets):
    items = {}
    for net in pnl.split("\n\tnet ")[1:]:
        for block in re.findall(r"feedthroughs\s*\{([^}]*)\}", net):
            name = net.splitlines()[0].strip()
            check(name in {p+"_dup_1" for p in "abcd"}, "not an input")
            tile, slice_id, pin, lane, output = re.fullmatch(
                r"(x\d+y\d+)_([0-3])\(([abcd])([01])\.(fx?)\4\)", block.strip()).groups()
            key = ("G" if output == "fx" else "F")+lane
            if key == "F0" and int(slice_id) < 2:
                rows = locate(tile+"z"+slice_id)
            else:
                delta = locate(tile+"z0")[0] - locate("x1y56z0")[0]
                rows = [address+delta for address in offsets[f"z{slice_id}_{key}"]]
            check(name[0] not in items, "multiple passes on an input")
            items[name[0]] = ("abcd".index(pin), rows)
    return items


def build(site, rows, items, fault):
    text = Path("/window.toml").read_text()
    text = re.sub(r"^arcs = \[.*?\]\n(?=\n)", "", text, flags=re.S | re.M)
    text = re.sub(r"^(?:timing_source|delay_ps) = .*?\n", "", text, flags=re.M)
    text = text.replace('"timing", ', '').replace("sdf-local-r1", "local-bridge-r1")
    text = text.replace('"@rows"', json.dumps(rows))
    text = text.replace("[recipe]", "pools = {"+", ".join(f"pass_{p}=1" for p in items)+"}\n\n[recipe]")
    pin = next(iter(items))
    if fault == "busy":
        text = text.replace('mode = "lookup"', f'mode = "lookup"\nclaims = {{pass_{pin}=1}}')
    if fault == "write":
        text = text.replace('mode = "lookup"', 'mode = "lookup"\nwrites = [{bit='
                            + str(items[pin][1][0])+', value=true}]')
    for p, (axis, addresses) in items.items():
        if fault == "wrong" and p == pin:
            axis = (axis+1) % 4
        values = [f"{{bit={bit},value={json.dumps(bool(i & (1 << axis)))}}}"
                  for i, bit in enumerate(addresses)]
        key = f'to = "x{p}"\nwrites = []'
        check(text.count(key) == 1, "bridge endpoints")
        text = text.replace(key, f'to = "x{p}"\nclaims = {{pass_{p}=1}}\nwrites = [{", ".join(values)}]')
    check("@" not in text, "missing fields")
    path = Path("/out") / site / fault
    path.mkdir(parents=True)
    with (path / "device.toml").open("x") as f:
        f.write(text)


def verify(site, rows, items, root):
    def read(case):
        directory = Path("/runs")/(site+"-"+case)
        return (directory/"delivery/image.bit").read_bytes()

    def compare(case, reference):
        native = projection.frames(read(case))
        for _, addresses in items.values():
            check(truth(native, addresses) == truth(reference, addresses), "pass truth")
        check(truth(native, rows) == truth(reference, rows), "table")
        check(sum(int.from_bytes(f, "big").bit_count() for f in native)
              == truth(native, rows).bit_count() + 8 * len(items), "unexplained bit")
        return native

    original = pins.payload((root / "first/td/design.bit").read_bytes())
    inverse = pins.payload((root / "inverse/td/design.bit").read_bytes())
    a, b = compare("base", original), compare("edit", inverse)
    check(pins.changes(a, b) == set(rows) == pins.changes(original, inverse), "complement")
    reject("pass truth", compare, "wrong", original)
    pin = next(iter(items))
    for case, reason in (("busy", f"pool pass_{pin} exceeds capacity 1"),
                         ("write", f"at configuration bit {items[pin][1][0]};")):
        work = Path("/runs")/(site+"-"+case)
        log = (work/"stderr.log").read_text()
        check(not (work/"delivery").exists() and "E_IMPLEMENT" in log and reason in log, case)
    check(read("base") == read("restore"), "restore")
    return dict(passes=len(items), changed=len(rows), rejected=["busy", "write", "wrong"], restored=True)


def main():
    import check as reference
    pads = reference.pads(Path("/package/td.log").read_text(errors="replace"))
    locate = predict.predictor(pads)
    offsets = json.loads(Path("/fields.json").read_text())
    result = {}
    for source, positions in (("/far", sites.TEST), ("/boundary", sites.BOUNDARIES)):
        for site in positions:
            root = Path(source) / site
            items = statements((root / "first/td/design.pnl").read_text(), locate, offsets)
            if not items:
                continue
            if Path("/out").is_dir():
                for mode in ("normal", "busy", "write", "wrong"):
                    build(site, locate(site), items, mode)
                result[site] = len(items)
            else:
                result[site] = verify(site, locate(site), items, root)
    check(len(result) == 11, "site count")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
