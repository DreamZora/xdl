"""Check the contents of a design-independent, downloadable device bundle."""
from argparse import ArgumentParser
from collections import Counter
import json
from mmap import mmap, ACCESS_READ
from pathlib import Path
from struct import Struct

PARTS = {"ice40": ("hx1k-tq144", "hx8k-ct256", "up5k-sg48"),
         "gatemate": ("ccgm1a1-fbga324",)}
NOTICE = {"ice40": "NOTICE.ice40", "gatemate": "PEPPERCORN-LICENSE"}
HEADER = Struct("<4I")
WORD = Struct("<I")


def members(folder, expected):
    actual = {p.name for p in folder.iterdir()}
    if actual != set(expected) or any(p.is_symlink() for p in folder.iterdir()):
        raise ValueError(f"{folder}: unexpected or missing entries: {sorted(actual)}")


def switches(data, wires, bits):
    pos = count = 0
    while pos < len(data):
        if len(data) - pos < HEADER.size:
            raise ValueError("truncated switch header")
        src, dst, _, n = HEADER.unpack_from(data, pos)
        if src >= wires or dst >= wires:
            raise ValueError(f"switch {count}: wire out of bounds")
        pos += HEADER.size
        end = pos + n * WORD.size
        if end > len(data):
            raise ValueError("truncated switch settings")
        for (write,) in WORD.iter_unpack(data[pos:end]):
            if write >= 2 * bits:
                raise ValueError(f"switch {count}: configuration address out of bounds")
        pos = end
        count += 1
    if not count:
        raise ValueError("empty switch table")
    return count


def check_identity(meta, expected):
    identity = f'{meta["part"]}-{meta["package"]}'
    if identity != expected:
        raise ValueError(f"wrong target: {identity}")
    return identity


def inspect(folder):
    members(folder, ("device.json", "switches.bin"))
    meta = json.loads((folder / "device.json").read_bytes())
    identity = check_identity(meta, folder.name)
    try:
        check_identity(meta, folder.name + "-wrong-package")
    except ValueError:
        pass
    else:
        raise ValueError("wrong package was not rejected")
    if meta["schema"] != 1 or not meta["revision"] or not meta["recipe"]["frames"]:
        raise ValueError(f"{identity}: invalid metadata")
    wires, bits = meta["wires"], meta["bits"]
    if not (wires > 0 and bits > 0 and all(0 <= bit < bits for bit in meta["ones"])):
        raise ValueError(f"{identity}: invalid geometry")
    names = set()
    kinds = Counter()
    for site in meta["sites"]:
        name = site["name"]
        if not name or name in names or not site["resources"] or not site["pins"]:
            raise ValueError(f"{identity}: invalid or repeated site {name}")
        if any(not 0 <= n < wires for n in site["pins"].values()):
            raise ValueError(f"{name}: wire out of bounds")
        for group in (site.get("writes", []), *site.get("params", [])):
            if any(not 0 <= value < 2 * bits for value in group):
                raise ValueError(f"{name}: configuration address out of bounds")
        names.add(name)
        kinds[site["kind"]] += 1
    if not {"lut", "dff", "input", "output", "clock"} <= kinds.keys():
        raise ValueError(f"{identity}: missing sites")
    with (folder / "switches.bin").open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as data:
        count = switches(data, wires, bits)
        try:
            switches(data[:HEADER.size - 1], wires, bits)
        except ValueError as err:
            if str(err) != "truncated switch header":
                raise
        else:
            raise ValueError("truncated switch was not rejected")
    return dict(target=identity, revision=meta["revision"], sites=kinds, bits=bits, wires=wires, switches=count)


if __name__ == "__main__":
    args = ArgumentParser(description=__doc__)
    args.add_argument("family", choices=PARTS)
    args.add_argument("directory", type=Path)
    ns = args.parse_args()
    root = ns.directory
    notice = NOTICE[ns.family]
    parts = PARTS[ns.family]
    members(root, (*parts, notice, "SOURCES", "SHA256SUMS"))
    if not (root / notice).read_text().strip() or not (root / "SOURCES").read_text().strip():
        raise ValueError("missing notice or provenance")
    for part in parts:
        print(json.dumps(inspect(root / part)), flush=True)
