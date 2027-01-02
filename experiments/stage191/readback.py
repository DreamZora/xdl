"""Compare image-only native inspection to independently checked protocol fixtures."""
from binascii import crc_hqx
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage133bind.sandbox import isolate
from .transport import check


HERE = Path(__file__).resolve().parent


def inspect(exe, device, image, *selectors, reject=False):
    # Never mount a worktree, a design or a directory containing other
    # deliveries. Even a device.toml in the test tree is bound individually.
    files = (device/"device.json", device/"switches.bin") if device.is_dir() else (device,)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root/"image.bit").write_bytes(image)
        args = isolate(exe, root)
        for path in files:
            args.extend(["--ro-bind", path.resolve(strict=True), "/data/"+path.name])
        args.extend(["/xumi", "device", "inspect", "/data", "--image", "image.bit", *selectors])
        proc = subprocess.run(args, capture_output=True, text=True, timeout=90)
        if reject:
            check(proc.returncode == 1 and not proc.stdout and "E_DEVICE_INSPECT" in proc.stderr,
                  ("bad image not rejected", selectors, proc.returncode, proc.stderr[:300]))
            return
        check(proc.returncode == 0, (device, selectors, proc.stderr[:500]))
        report = json.loads(proc.stdout)
        info = report["image"]
        check(report["status"] == "ok" and info["bytes"] == len(image)
              and all(type(info[key]) is int and info[key] >= 0
                      for key in ("packets", "skipped", "trimmed_bytes")), info)
        return report


def bits(exe, device, image, expected):
    selectors = [arg for index in expected for arg in ("--bit", str(index))]
    report = inspect(exe, device, image, *selectors)
    for (index, (value, sent)), observed in zip(expected.items(), report["matches"], strict=True):
        check(observed["bit"] == index and observed["value"] is bool(value) and observed["sent"] is sent,
              (device, index, value, sent, observed))
    return report["image"]


def flip(image, index):
    damaged = bytearray(image)
    damaged[index] ^= 1
    return damaged


def single(exe):
    device = HERE.parent/"stage184/description/device.toml"
    args = ("--site", "cell", "--bit", "1", "--switch", "a")

    def query(data, raw, expected):
        report = inspect(exe, data, raw, *args)
        site, bit, switch = report["matches"]
        check(site["values"] == expected and bit["value"] is True and bit["sent"] is True
              and switch["compatible"] is True and report["image"]["packets"] == 1, report)
        return site["values"]

    first = query(device, b"\x6e", [False, True, True, False])
    edited = query(device, b"\x4e", [False, True, False, False])
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        command = [*isolate(exe, root), "--ro-bind", device, "/data/device.toml",
                   "/xumi", "device", "compile", "/data", "--out", "pack"]
        subprocess.run(command, capture_output=True, text=True, timeout=30, check=True)
        packed = root/"pack/device.pir.json"
        for malformed in (b"", b"\x6e\0"):
            inspect(exe, packed, malformed, *args, reject=True)
        query(packed, b"\x6e", first)
    return dict(first=first, edited=edited, rejected=["empty", "extra"], restored_from_package=True)


def conditional(exe):
    """Generate sparse coordinate/data pairs from wire rules, not the encoder."""
    def packet(command, payload):
        header = bytes([command, len(payload)])
        body = header + crc_hqx(header, 0xffff).to_bytes(2, "big") + payload
        return bytes([(len(body) + 2) * 8]) + body + crc_hqx(body, 0xffff).to_bytes(2, "big")

    frames = []
    image = bytearray()
    for i in range(4096):
        shared = f"when=[{16*i},16],reset=true,length=1,header_checksum=true,checksum=true"
        frames.extend([f"{{{shared},prefix=[41],data=[{i//256},{i%256}]}}",
                       f"{{{shared},prefix=[42],source=[{16*i},2],trim=true}}"])
        if i % 2 == 0:
            image += packet(41, i.to_bytes(2, "big")) + packet(42, b"\xa0")
    template = (HERE.parent/"stage184/description/device.toml").read_text()
    device = template.replace("bits = 8", 'bits = 65536\nzero_reset = "test memory reset to zero"')
    device = device.replace("frames = [{source = [0, 1]}]", "block_length = 1\nframes = [\n"
                            + ",\n".join(frames) + "\n]")
    points = {i*16 + bit: (i % 2 == 0 and bit in (0, 2), i % 2 == 0 and bit < 8)
              for i in (0, 1, 254, 255, 256, 4094, 4095) for bit in (0, 1, 2, 7, 8, 15)}
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/"device.toml"
        path.write_text(device)
        expected = dict(bytes=34816, packets=4096, skipped=4096, trimmed_bytes=2048)
        observed = bits(exe, path, image, points)
        check(observed == expected, observed)
        broken = {"crc": flip(image, -1), "duplicate": image[:17] + image,
                  "partial_group": image[:-8]}
        for invalid in broken.values():
            inspect(exe, path, invalid, "--bit", "0", reject=True)
        check(bits(exe, path, image, points) == expected, "conditional recovery")
    return dict(image=observed, checked=len(points), rejected=list(broken), restored=True)


def exercise(exe, products):
    result = {"single": single(exe), "conditional": conditional(exe)}

    def read(case):
        return (products/case/"image.bit").read_bytes()

    # Each protocol has already been decoded without querying Xumi. Only
    # fixtures and resulting bytes, never report metadata, drive these checks.
    base = read("base")
    device = HERE/"device.toml"
    # Addresses 3219 and 6438 begin records zero and one, site fields
    # are in the last record. Swap records without disturbing the padding.
    corrupt = {"swap": base[:2] + base[411:820] + base[2:411] + base[820:],
               "ECC": flip(base, 210), "padding": flip(base, 820),
               "address": flip(base, 3), "truncated": base[:-1]}
    for label, broken in corrupt.items():
        if label != "truncated":
            broken = broken[:-2] + crc_hqx(broken[:-2], 0xffff).to_bytes(2, "big")
        inspect(exe, device, broken, "--bit", "0", reject=True)
    points = {i: (i == 3219, True) for i in (1599, 1600, 3218, 3219, 6437, 6438, 9656)}
    grouped = {}
    for case, word in (("base", 0x376), ("other", 0x0f6), ("edit", 0x378)):
        expected = {i: (word >> i & 1, True) for i in range(10)}
        grouped[case] = bits(exe, device, read(case), expected | points)
    result["banks"] = dict(images=grouped, rejected=list(corrupt))

    device = HERE/"blocks/device.toml"
    blocks = read("blocks")
    for at in (5, 43):
        inspect(exe, device, flip(blocks, at), "--bit", "1", reject=True)
    result["blocks"] = bits(exe, device, blocks, {1: (True, True), 7: (False, True)})

    device = HERE/"initialization/device.toml"
    image = read("row-sparse")
    row_buffer, = inspect(exe, device, image, "--site", "row_buffer")["matches"]
    values = row_buffer["values"]
    ones = [0, 18+8, 510*18+9, 511*18+17]
    check(len(values) == 9216 and all(type(v) is bool for v in values)
          and [i for i, value in enumerate(values) if value] == ones, "RAM lane readback")
    result["ram"] = dict(rows=len(values), set_bits=ones)

    device = HERE/"span/device.toml"
    image = read("span-first")
    # A query for the first bit must validate the remainder of the stream.
    failures = {"last_length": -495, "last_payload": -9, "last_crc": -6, "last_padding": -1}
    for at in failures.values():
        inspect(exe, device, flip(image, at), "--bit", "0", reject=True)
    restored = {}
    for case, value in (("span-first", 1), ("span-edit", 0), ("span-retry", 1)):
        targets = {0: (1, True), 2457546: (value, True), 4915135: (1, True)}
        info = bits(exe, device, read(case), targets)
        check(info["packets"] == 1260 and info["skipped"] == info["trimmed_bytes"] == 0, info)
        restored[case] = dict(image=info, row_2=value)
    result["span"] = dict(images=restored, rejected=list(failures))
    return result
