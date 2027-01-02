"""Match source selections to the actual absolute rows before reading the two lamps."""
import json
from pathlib import Path
import re
import sys

from frames import check
from pins import at, changes
from readback import payload

MASKS = (0, 1, 2, 3, 0)


def change(text, mask):
    for lane in range(2):
        field = f"REG{lane}_SD:MI"
        check(text.count(field) == 1, "register source")
        if (mask >> lane) & 1:
            text = text.replace(field, f"REG{lane}_SD:F")
    return text


def prepare(result):
    for tag, tile in (("training", "x1y56"), ("test", "x38y4")):
        written = 0
        for z in range(4):
            root = Path("/", tag, str(z))
            text = (root/"base.pnl").read_text()
            check(f"location {tile}_{z};" in text and text.count("DFFMODE:FF") == 1, "two registers")
            for n, mask in enumerate(MASKS):
                stem = Path("/inputs", tag, f"z{z}-{n}")
                with stem.with_suffix(".pnl").open("x") as out:
                    out.write(change(text, mask))
                with stem.with_suffix(".adc").open("xb") as out:
                    out.write((root/"base.adc").read_bytes())
                written += 1
        result[tag] = written


def collect(tag, z):
    base = None
    images = []
    for n, mask in enumerate(MASKS):
        root = Path("/selectors", tag, f"z{z}-{n}")
        check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD exit")
        log = (root/"td.log").read_text(errors="replace").lower()
        check("error:" not in log and "warning:" not in log, "TD diagnostic")
        text = (root/"td/check.pnl").read_text()
        text = re.sub(r"phyID=\d+", "phyID", text[text.index("Pnl Version:"):])
        if base is None:
            base = text
            check("MODE:LOGIC" in text and text.count("DFFMODE:FF") == 1 and
                  all("element, mi["+str(i)+"]" in text for i in range(2)), "reloaded pins")
        check(text == change(base, mask), "TD rewired a register")
        images.append(payload((root/"td/design.bit").read_bytes()))
    return images


def calibrate(output, locate):
    table = {}
    occupied = set()
    for tag, tile in (("training", "x1y56"), ("test", "x38y4")):
        delta = locate(tile+"z0")[0]-locate("x1y56z0")[0]
        rows = output[tag] = []
        for z in range(4):
            images = collect(tag, z)
            diffs = [changes(image, images[0]) for image in images]
            summary = dict(z=z, changes=list(map(len, diffs)))
            rows.append(summary)
            if tag == "training":
                for i in range(2):
                    check(len(diffs[1+i]) == 1, "non-unit selector")
                    address, = diffs[i+1]
                    check(address not in occupied, "overlapping selectors")
                    occupied.add(address)
                    table[z, i] = address, at(images[0], address)
            points = [table[z, lane][0]+delta for lane in range(2)]
            for mask, data, diff in zip(MASKS, images, diffs, strict=True):
                expected = {point for lane, point in enumerate(points) if mask >> lane & 1}
                check(expected == diff, "unexplained changes")
                for lane, point in enumerate(points):
                    check(at(data, point) == table[z, lane][1] ^ (mask >> lane & 1), "absolute selection")
            summary.update(absolute=10, wrong=0, restored=images[-1] == images[0])
    return table


if __name__ == "__main__":
    report = {}
    try:
        if sys.argv[1] == "inputs":
            prepare(report)
        else:
            import check as reference
            from predict import predictor
            locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
            fields = calibrate(report, locate)
    finally:
        print(json.dumps(report, indent=2))
