"""Recover physical balls and truth from upstream frame dumps, not a placement report."""
import argparse
from functools import cache
import json
from pathlib import Path
import subprocess

from experiments.evidence_output import new_report
from experiments.stage196.harness import emit
from .. import artix, xc7_bank, xc7_io, xc7_transport
from ..common import Audit, REVISIONS, check
from ..xc7_transfer import WORDS
from .__main__ import compare, framing, tool


BASE = dict(a="K17", b="L17", q="M19")


def cases():
    yield "direct", BASE, False
    for a, b in (("K17", "L17"), ("L17", "K17")):
        for q in ("M19", "M18"):
            pins = dict(a=a, b=b, q=q)
            yield a+"-"+q, pins, False
            yield a+"-"+q+"-changed", pins, True
    yield "restore", BASE, False


def from_dump(tokens, inv, transmitted):
    # bitread does not emit region pads. Preserve only those bytes from
    # the transfer and fill every real frame from the validated text dump.
    data = bytearray(inv.size)
    for pad in inv.pads:
        data[pad:pad+808] = transmitted[pad:pad+808]
    for i, offset in enumerate(inv.offsets.values()):
        start = i*103 + 2
        words = (int(word, 16) for word in tokens[start:start+101])
        WORDS.pack_into(data, offset, *words)
    return data


def exercise(images, work, audit, report):
    @cache
    def read(path):
        return audit.read("xray", "artix7/"+path)

    prior = json.loads((images/"xray.json").read_bytes())
    check("bitread run", (prior["status"], prior["revision"], prior["part"], prior["database"]),
          ("pass", report["revision"], artix.PART, REVISIONS["xray"]))
    check("reader source", prior["bitread"], "c9f02d8576042325425824647ab5555b1bc77833")
    report["bitread"] = prior["bitread"]
    reference = images.parent/"xc7-io"
    local = json.loads((reference/"report.json").read_bytes())
    check("I/O run", (local["status"], local["revision"]), ("pass", report["revision"]))
    check("natural pin order inputs", [d["label"] for d in local["deliveries"]],
          [label for label, _, _ in cases()])

    artix.part_id(artix.part_record(read))
    grid = json.loads(read("xc7a50t/tilegrid.json"))
    report["topology"] = xc7_io.topology(audit, read, grid)
    inv = xc7_bank.Inventory(xc7_bank.addresses(audit))
    reader = xc7_io.Reader(inv, read, grid)

    for label, pins, changed in cases():
        report["checking"] = label
        image = images / ("io-"+label) / "work/out/image.bit"
        stream = image.read_bytes()
        transmitted, crc = xc7_transport.parse(stream)
        expected = (reference / label / "work/out/image.bit").read_bytes()
        framing(stream, expected, inv)
        tokens = tool(work/"build/bitread", image, work/("io-"+label+".frames"))
        summary = compare(tokens, inv, expected)
        data = from_dump(tokens, inv, transmitted)
        decoded = reader.decode(data, pins, changed)
        ports = {"I2": decoded["a3"], "I4": decoded["a5"]}
        check(label+" physical inputs", ports, {"I2": pins["a"], "I4": pins["b"]})
        report["decoded"][label] = dict(pins=pins, change=changed, ports=ports,
                                        crc32c=f"{crc:08x}", **summary, **decoded)

        if label == "direct":
            initial = stream
            reader.faults(audit, data, BASE)
        elif label == "K17-M18":
            audit.reject("ball", "M18", reader.decode, data, BASE, False)
        elif label == "L17-M19":
            audit.reject("physical row 4", 1, reader.decode, data, BASE, False)
        elif label == "restore":
            check("rollback", stream == initial, True)
        if changed:
            delta = ordinary ^ reader.ones(data)
            check(label+" function-only edit", (len(delta), delta <= set(reader.lut)), (16, True))
        else:
            ordinary = reader.ones(data)
    del report["checking"]
    report.update(status="pass", restored=True, board="not_run", timing="not_verified", start_command=False)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("images", type=Path)
    cli.add_argument("work", type=Path)
    args = cli.parse_args()
    output = new_report(args.images / "xray-pads.json")
    audit = Audit()
    report = dict(revision=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                  database=REVISIONS["xray"], part=artix.PART, inputs=audit.inputs,
                  rejections=audit.rejections, decoded={}, status="failed")
    try:
        exercise(args.images, args.work, audit, report)
    except Exception as exc:
        report["failure"] = str(exc)
        raise
    finally:
        emit(output, report)


if __name__ == "__main__":
    main()
