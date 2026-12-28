"""Inspect a flat HX1K single-block mapping and optionally verify every INIT bit."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import tomllib

PROFILE = Path(__file__).with_name("hx1k.toml")
LANES = (0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15)
WIDTHS = {"RADDR": 11, "WADDR": 11, "MASK": 16, "WDATA": 16, "RDATA": 16,
          "RCLK": 1, "WCLK": 1, "WE": 1, "RE": 1, "WCLKE": 1, "RCLKE": 1}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def inspect(net, expected=None):
    profile = tomllib.loads(PROFILE.read_text())
    cap = profile["capabilities"]["ram"]
    require(cap["shapes"] == [[16, 256]] and cap["modes"] == ["read_old"], "unsupported profile")
    blocks = [(n, c) for n,c in net["cells"].items() if c["type"].startswith(cap["cell"])]
    require(len(blocks) == 1, "expected one memory block")
    name, cell = blocks[0]
    require(cell["type"] == cap["cell"], "expected rising-edge memory")
    p = cell["parameters"]
    require(p["READ_MODE"] == p["WRITE_MODE"] == "00", "expected 256x16 read and write")
    pins = cell["connections"]
    for pin, width in WIDTHS.items():
        direction = "output" if pin == cap["output"] else "input"
        require(cell["port_directions"][pin] == direction and len(pins[pin]) == width,
                f"wrong {name}.{pin} direction or width")
    require(pins["RCLK"] == pins["WCLK"] and type(pins["WCLK"][0]) is int, "expected one clock")
    require(len(set(pins["RDATA"])) == 16 and all(type(x) is int for x in pins["RDATA"]),
            "missing or shorted read bit")
    if expected is not None:
        require(len(expected) == 256 and all(0 <= v <= 65535 for v in expected), "wrong image shape")
    known = 0
    for field in range(16):
        label = f"INIT_{field:X}"
        bits = p[label]
        require(re.fullmatch("[01x]{256}", bits), f"malformed {label}")
        for offset, digit in enumerate(reversed(bits)):
            known += digit != "x"
            if expected is not None:
                addr = field*16 + offset//16
                bit = LANES[offset%16]
                require(digit == str((expected[addr] >> bit) & 1),
                        f"{name}.{label}[{offset}] row={addr} bit={bit}")
    return dict(target=profile["target"], cell=cell["type"], instance=name, width=16, depth=256,
                known_bits=known, image_checked=expected is not None, status="inspected",
                timing="not_run", functional_replay="not_run", source_binding="not_checked")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("netlist", type=Path, help="flattened mapped.json from ice40.ram:map")
    parser.add_argument("--top", required=True)
    parser.add_argument("--image", type=Path, help="256 hex lines in logical address order")
    args = parser.parse_args()
    try:
        data = args.netlist.read_bytes()
        expected = image_hash = None
        if args.image:
            raw = args.image.read_bytes()
            words = raw.decode("ascii").splitlines()
            require(all(re.fullmatch("[0-9a-fA-F]{1,4}", w) for w in words), "malformed image")
            expected = [int(w, 16) for w in words]
            image_hash = sha256(raw).hexdigest()
        result = inspect(json.loads(data)["modules"][args.top], expected)
        result.update(top=args.top, netlist=sha256(data).hexdigest(), image=image_hash)
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, AttributeError, IndexError, TypeError, KeyError, ValueError) as error:
        print(f"E_RAM {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
