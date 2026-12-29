"""Check the frozen 1.0.0 -> 1.0.1 library migration without installing either compiler."""
from pathlib import Path

from ..stage72 import digest, encode, require
from ..stage83systems import read

HERE = Path(__file__).resolve().parent
RELEASE = {"1.0.0": "ad5f564fdd35b40d89dcfbdb6407db8491f6cbf07c08b8b938b25b2bbacf1e7f",
           "1.0.1": "7a60b9deedc58df4c71103ce3a1b7583eeb9863c3c4d863e03e12a8d90af8ac7"}
POINTS = {"XStored": [{"W": i} for i in range(1, 17)],
          "XExtend": [{"W": i, "E": 3} for i in (8, 16)],
          "XNarrow": [{"W": i, "N": 8} for i in (9, 13)]}
STAMP = "1234a2644f8fb03fc4d27c3697520441522ab6974cae39a52808c7c60d004482"


def vectors(name, width):
    mask = (1 << width) - 1
    if name == "XStored":
        full = payload = 0
        for i, (rst, valid, value, ready) in enumerate((
                (1, 1, mask, 0), (0, 1, mask, 0), (0, 1, 0, 0), (0, 1, 0, 1),
                (0, 1, mask, 1), (0, 0, 0, 1), (0, 1, mask, 0), (1, 1, 0, 1))):
            accept = int(not full or ready)
            row = dict(inputs=dict(rst=rst, valid_in=valid, data_in=value, ready_out=ready))
            if i:
                row["before"] = dict(valid_out=full, ready_in=accept, data_out=payload)
            if rst:
                full = payload = 0
            elif accept:
                full = valid
                if valid:
                    payload = value
            row["expect"] = dict(valid_out=full, ready_in=int(not full or ready), data_out=payload)
            yield row
        return
    half = 1 << (width - 1)
    for word in sorted({v & mask for v in (0, 1, -1, 127, 128, 129, -127, -128, -129,
                                           half, half + 1, half - 1, 0x55aa, 0xaa55)}):
        signed = word if word < half else word - (mask + 1)
        if name == "XExtend":
            outputs = dict(zero_ext=word, sign_ext=signed % (1 << (width + 3)))
        else:
            clipped = min(127, max(-128, signed))
            outputs = dict(low_bits=word % 256, saturated=clipped % 256, clipped=int(clipped != signed))
        yield dict(inputs=dict(data_in=word), expect=outputs)


def samples(rows):
    return [dict(after=row["expect"], before=row.get("before"), sample=i)
            for i, row in enumerate(rows, 1)] + [
        dict(checked=len(rows), engine="interpreter", samples=len(rows), status="ok")]


def review(result=None):
    data = read(HERE / "results.json") if result is None else result
    require(data["old"] == data["new"] == data["rollback"], "different pins or replies")
    total = 0
    for name, points in POINTS.items():
        records = data["old"][name]
        require([row["signature"]["parameters"] for row in records] == points, "parameter coverage")
        for point, entry in zip(points, records):
            rows = list(vectors(name, point["W"]))
            require(entry["vectors"] == digest(encode(rows)) and entry["reply"] == digest(encode(samples(rows))),
                    "simulation mismatch")
            total += len(rows)
    require(digest(encode(data)) == STAMP, "changed identities, defaults, catalog, calls or locks")
    return dict(compiler=data["kits"]["1.0.1"]["compiler"], points=sum(map(len, POINTS.values())),
                samples_per_install=total, phases=3, standard=3, removed=42)
