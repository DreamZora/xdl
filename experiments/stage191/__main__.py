"""Run isolated native deliveries. Read only image.bit to check the wire protocol."""
import argparse
from binascii import crc_hqx
from itertools import product
import json
from pathlib import Path
from struct import unpack_from
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage133bind.sandbox import isolate
from experiments.stage191 import initialization, readback, span, words
from experiments.stage191.transport import exercise


HERE = Path(__file__).resolve().parent
ORIGINAL = HERE.parent / "stage184/description/examples"
PART = (HERE / "device.toml").read_text()
DESIGN = (HERE / "timed.xum").read_text()
PINS = (HERE / "pins.json").read_text()
# Expected columns, calculated from individual low-word bits before delivery.
# The three control bits at 7..9 are above the truth and route bits.
CHECK = {0: 0, 1: 0x320, 0x376: 0x325, 0x0f6: 3, 0x378: 5}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def checksum(body):
    return crc_hqx(body, 0xffff).to_bytes(2, 'big')


def decode(image, expected):
    require(len(image) == 2847, "image length")
    require(image[:2] == b'\xaa\x55', "preamble")
    require(image[-2:] == checksum(image[:-2]), "stream CRC")
    records = [(0, 0x1234, 1), (0, 0x1235, 0), (1, 0x2010, expected)]
    pos = 2
    for i, (region, address, low) in enumerate(records):
        require(unpack_from('<BH', image, pos) == (region, address), f"record {i}: address")
        require(unpack_from('>H', image, pos+3)[0] == 101, f"record {i}: size")
        words = unpack_from('>101I', image, pos+5)
        require(words[0] == low, f"record {i}: data {words[0]:#x} != {low:#x}")
        require(words[50] == CHECK[low], f"record {i}: ECC")
        require(not any(words[1:50] + words[51:]), f"record {i}: extra data")
        pos += 409
        if i in (1, 2):
            require(image[pos:pos+808] == bytes(808), f"record {i}: padding")
            pos += 808
    require(pos == len(image) - 2, "unexpected tail")
    value = words[0]
    require(value & 0x70 == 0x70, "open switch")
    for a, b in product(range(2), repeat=2):
        q = (value >> (a + 2*b)) & 1
        require(q == (a & b if expected == 0x378 else a ^ b), f"bad output for {a},{b}")


def controls(image):
    # Recheck the CRC after editing to distinguish structural failures from
    # a decoder that only sees a bad stream checksum.
    def flip(index):
        return image[:index] + bytes([image[index] ^ 1]) + image[index+1:]

    cases = {
        "image length": image[:820] + image[1224:],
        "record 0: address": flip(3),
        "record 0: ECC": flip(210),
        "record 1: data": flip(419),
        "record 1: padding": flip(820),
        "stream CRC": flip(len(image) - 1),
    }
    for label, bad in cases.items():
        if label != "stream CRC":
            bad = bad[:-2] + checksum(bad[:-2])
        try:
            decode(bad, 0x376)
        except ValueError as exc:
            require(str(exc).startswith(label), f"{label}: wrong rejection: {exc}")
        else:
            raise ValueError(f"undetected: {label}")
    return list(cases)


def passive(binary, root, deliver, reference, profiles):
    model = PART.replace('"idle_a", "idle_b"', '"idle_a", "idle_b", "control_row"')
    model = model.replace('site="idle_A"', 'resource="control_row"').replace(
        'site="idle_B"', 'resource="idle_b"')
    for profile in profiles:
        data = deliver("passive-"+profile, opt=profile, device=model)
        require(data == reference, "group resource changed the image or ranking")
    other = deliver("passive-other", device=model, pins=PINS.replace('"a":"1"', '"a":"4"'))
    decode(other, 0x0f6)
    part = root / "part/device.toml"
    bit, = readback.inspect(binary, part, other, "--bit", "7")["matches"]
    require(bit["value"] is True, "inactive row failed to restore the default")
    deliver("passive-restore", device=model.replace('resource="control_row"', 'resource="typo"'),
            error="unknown member resource")
    restored = deliver("passive-restore", device=model)
    require(restored == reference, "row recovery")
    zero, one, trigger = readback.inspect(binary, part, restored, "--bit", "7", "--bit", "8",
                                           "--bit", "3219")["matches"]
    for item, value in ((zero, False), (one, True)):
        owner = dict(group="A", triggers=["first"], resource="control_row", value=value)
        require(owner in item["owners"] and item["sent"] and item["value"] is value, item)
    require(dict(group="A", triggers=["first"], member="first", value=True) in trigger["owners"],
            "lost trigger identity")
    return dict(profiles=len(profiles), inactive=bit, active=[zero, one], restored=True)


def fixed_checks(binary, root, deliver):
    from .words import modbus
    device = (ORIGINAL.parent/"device.toml").read_text().replace("ccitt_false", "modbus")
    device = device.replace("frames = [{source = [0, 1]}]", """frames = [
    {prefix=[49,50,51,52,53,54,55,56,57],checksum=true},
    {source=[0,1], reset=true, checksum=true},
    {reset=true, data=[0xec,0x64], zero_pad=188},
    {checksum=true},
    {reset=true, data=[0xae,0xfb,0,0,0,0,0,0,0,0], checksum=true},
]""")
    source = (ORIGINAL/"demo.xum").read_text()
    pins = (ORIGINAL/"pins.json").read_text()
    fixed = [b"123456789", bytes.fromhex("ec64")+bytes(188), bytes.fromhex("aefb")+bytes(8)]
    require([modbus(v).hex() for v in fixed] == ["374b", "5d01", "6044"], "wire checks")
    for name, word in (("original", 0x6e), ("changed", 0x1e), ("undo", 0x6e)):
        design = source.replace("a ^ b", "a & b") if name == "changed" else source
        image = deliver("modbus-"+name, device=device, source="demo.xum", pins=pins, design=design)
        expected = b"".join(v+modbus(v) for v in (fixed[0], bytes([word]), *fixed[1:]))
        require(image == expected, "fixed commands or payload changed")
        if name == "original":
            baseline = image
            for index in (9, 11, 204, 217):
                readback.inspect(binary, root/"part/device.toml", readback.flip(image, index),
                                 "--bit", "1", reject=True)
    require(image == baseline, "payload recovery")
    info = readback.bits(binary, root/"part/device.toml", image, {1: (1, True), 7: (0, True)})
    return dict(**info, rejected=4, restored=True)


def run(binary, root):
    prefix = isolate(binary, root) + ["/xumi", "implement"]
    (root / "part").mkdir()

    def deliver(name, *, opt=None, device=PART, design=DESIGN, pins=PINS, error=None,
                source="timed.xum", words=None):
        (root / "part/device.toml").write_text(device)
        (root / source).write_text(design)
        (root / "pins.json").write_text(pins)
        args = [] if opt is None else ["--opt", opt]
        if words is not None:
            (root / "rows.hex").write_text("".join(f"{w:05x}\n" for w in words))
            args += ["--image", "DATA=rows.hex"]
        p = subprocess.run([*prefix, source, "--pins", "pins.json", "--device-data", "part",
                            *args, "--out", name], capture_output=True, text=True, timeout=30)
        bundle = root / name
        if error is not None:
            require(p.returncode != 0 and error in p.stderr,
                    f"{name}: expected {error}: {p.stderr}")
            require(not bundle.exists(), f"{name}: partial output")
            return None
        require(p.returncode == 0, f"{name}: {p.stderr}")
        receipt = json.loads(p.stdout)
        require(receipt["implementation"] == "native", f"{name}: wrong producer")
        if opt is not None:
            require(receipt["optimization"]["opt"] == opt, f"{name}: wrong profile")
        return (bundle / "image.bit").read_bytes()

    reference = deliver("base", source="demo.xum", design=(ORIGINAL / "demo.xum").read_text(),
                        pins=(ORIGINAL / "pins.json").read_text())
    decode(reference, 0x376)
    require(deliver("timed") == reference, "adding the timing reference changed the payload")
    compact = PART.replace("source=3219},\n    {region=0, address=0x1235, source=6438",
                           "source=3219, repeat={count=2}")
    require(compact != PART, "expected two explicit records")
    spans = {"address_step must be positive": "count=2,address_step=0",
             "source end 9658": "count=2,stride_bits=3220",
             "unreferenced configuration bit at 9656": "count=2,stride_bits=3218"}
    for message, replacement in spans.items():
        deliver("ranged", device=compact.replace("count=2", replacement), error=message)
    ranged = deliver("ranged", device=compact)
    decode(ranged, 0x376)
    require(ranged == reference, "record expansion changed contents or padding")
    detected = controls(reference)
    decode(deliver("other", pins=PINS.replace('"a":"1"', '"a":"4"')), 0x0f6)
    decode(deliver("edit", design=DESIGN.replace("a ^ b", "a & b")), 0x378)
    profiles = [f"{goal}-{level}" for goal in ("area", "balanced", "timing")
                for level in (1, 2, 3)]
    for profile in profiles:
        image = deliver(profile, opt=profile)
        decode(image, 0x376)
        require(reference == image, f"{profile}: profile changed the transfer")

    resources = passive(binary, root, deliver, reference, profiles)
    faults = {
        "conflicting writes at bit 8": PART + """
[[groups]]
name = "inhibit"
triggers = ["first"]
members = [{site="first",bit=8,value=false}]
""",
        "does not fit": PART.replace("address=0x1235", "address=0x10000"),
        "unreferenced configuration bit at 9656": PART.replace("source=6438", "source=6437"),
        "zero_reset": PART.replace("[[recipe.frames]]",
                                   "[[recipe.frames]]\nsource=[0,1]\ntrim=true\n[[recipe.frames]]"),
    }
    for message, bad in faults.items():
        deliver("retry", device=bad, error=message)
    recovered = deliver("retry")
    decode(recovered, 0x376)
    require(recovered == reference, "restore differs")
    return {"bytes": len(reference), "profiles": profiles, "image_controls": detected,
            "device_controls": list(faults), "restored": True, "group_resources": resources,
            "bank_ranges": {"bytes": len(ranged), "rejected": list(spans), "restored": True},
            "modbus": fixed_checks(binary, root, deliver),
            "words": words.exercise(binary, deliver, ORIGINAL),
            "blocks": exercise(deliver, ORIGINAL), "initialization": initialization.exercise(deliver),
            "span": span.exercise(deliver, ORIGINAL), "image_only": readback.exercise(binary, root)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        print(json.dumps(run(args.xumi, Path(work))))


if __name__ == "__main__":
    main()
