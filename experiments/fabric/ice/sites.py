"""Expose only physical modes with complete pin and configuration mappings."""

from .database import TRUTH


def logic_sites(db):
    for (x, y), tile in db.tiles.items():
        if tile != "logic":
            continue
        for z in range(8):
            lc = f"LC_{z}"
            dest = db.wires[x, y, f"lutff_{z}/out"]
            inputs = {f"I{i}": db.wires[x, y, f"lutff_{z}/in_{i}"] for i in range(4)}
            resource = db.resource(x, y, z)
            truth = [2 * db.bit(x, y, lc, index) for index in TRUTH]
            register = 2 * db.bit(x, y, lc, 9)
            yield dict(
                name=f"X{x}Y{y}/lut{z}", kind="lut", x=x, y=y,
                resources=[resource], pins=dict(inputs, O=dest),
                writes=[register], params=[[addr + 1] for addr in truth],
            )
            # Dedicated DFF mode uses the same LC as a LUT. Configure the
            # entire truth table as I0, not just the two reachable entries.
            yield dict(
                name=f"X{x}Y{y}/dff{z}", kind="dff", x=x, y=y,
                resources=[resource],
                pins=dict(D=inputs["I0"], Q=dest, CLK=db.wires[x, y, "lutff_global/clk"]),
                writes=[register + 1, 2 * db.bit(x, y, "NegClk")]
                       + [addr + (i & 1) for i, addr in enumerate(truth)],
            )


def io_sites(db):
    for pad, pos in db.pads.items():
        x, y, z = pos
        u, v, sub = db.ieren[pos]
        modes = {
            "input": {"O": db.wires[x, y, f"io_{z}/D_IN_0"]},
            "output": {"I": db.wires[x, y, f"io_{z}/D_OUT_0"]},
        }
        if pos in db.globals:
            network = db.globals[pos]
            modes["clock"] = {"O": db.wires[x, y, f"glb_netwk_{network}"]}
        for kind, pins in modes.items():
            output = kind == "output"
            pin_type = 25 if output else 1
            writes = [2 * db.bit(x, y, f"IOB_{z}.PINTYPE_{i}") + ((pin_type >> i) & 1)
                      for i in range(6)]
            # HX1K IE is low-active. Pullups on used pads are disabled.
            ie = output if db.device == "1k" else not output
            writes.append(2 * db.bit(u, v, f"IoCtrl.IE_{sub}") + ie)
            writes.append(2 * db.bit(u, v, f"IoCtrl.REN_{sub}") + 1)
            if db.device == "5k":
                writes.append(2 * db.bit(u, v, f"IoCtrl.cf_bit_{39 - 4 * sub}") + 1)
            if kind == "clock":
                writes.append(2 * db.pad_bits[f"padin_glb_netwk.{network}"] + 1)
            yield dict(
                name=f"X{x}Y{y}/{kind}{z}", kind=kind, x=x, y=y, pad=pad,
                resources=[db.resource(x, y, z)], pins=pins, writes=writes,
            )
