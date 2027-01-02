"""Exercise two simultaneous LUT passes with isolated, single-executable deliveries."""
import argparse
from binascii import crc_hqx
import json
from pathlib import Path
import subprocess

from experiments.stage175.native.verify import require
from experiments.stage196.harness import Kit, PACK, SOURCE, edit, emit
from experiments.through197.kits.models import check_bundle
from .oracle import WINNERS, check_delivery, decode, identify, ranking

HERE = Path(__file__).resolve().parent
DEVICE = (HERE / "device.toml").read_text()
TOP = "bridge_pair.xum"
PINS = (HERE / "pins.json").read_bytes()


def deliver(kit, name, profile, data, period=1000, operation="xor", failure=None):
    source = edit((HERE / TOP).read_text(), "1000ps", f"{period}ps")
    if operation == "and":
        source = edit(source, "a ^ b", "a & b")
    dest = kit.out / name
    reply = kit.command(dest, {**data, TOP: source, "pins.json": PINS}, "implement", TOP,
                        "--pins", "pins.json", "--seed", "1", "--device-data", "data",
                        "--opt", profile, "--out", "out",
                        reject=("E_IMPLEMENT", failure) if failure else ())
    if failure:
        return reply
    files = {p.name: p.read_bytes() for p in (dest / "work/out").iterdir()}
    check_bundle(reply, files, PINS)
    return files, reply


def accepted(kit, results, name, profile, data, **kwargs):
    files, report = deliver(kit, name, profile, data, **kwargs)
    row = check_delivery(files, report, kwargs.get("period", 1000), profile, kwargs.get("operation", "xor"))
    results["delivered"][name] = row
    return files


def expect_error(reason, function, *args):
    try:
        function(*args)
    except ValueError as exc:
        require(str(exc) == reason, (reason, str(exc)))
        return reason
    raise ValueError(f"missed: {reason}")


def image_faults(original):
    detected = []
    for bit, reason in ((15, "a truth"), (31, "b truth"), (47, "logic truth"),
                        (52, "branches"), (48, "trunk drivers"), (57, "logic selector")):
        broken = bytearray(original)
        broken[bit // 8] ^= 1 << (bit % 8)
        broken[8:] = crc_hqx(broken[:8], 0xffff).to_bytes(2, "big")
        detected.append(expect_error(reason, decode, broken, "xor"))
    broken = bytearray(original)
    broken[7] = 3  # A drives q and is still selected as the pass for a.
    broken[8:] = crc_hqx(broken[:8], 0xffff).to_bytes(2, "big")
    detected.append(expect_error("double occupation", decode, broken, "xor"))
    broken[-1] ^= 1
    detected.append(expect_error("CRC", decode, broken, "xor"))
    require(decode(original, "xor") == "CPP", "image recovery")
    return detected


def cases(kit, result):
    source = {SOURCE: DEVICE}
    kit.command(kit.out / "pack", source, "device", "compile", "data", "--out", "out")
    packed = {PACK: (kit.out / "pack/work/out/device.pir.json").read_bytes()}
    runs = result["delivered"] = {}
    violations = result["violations"] = {}
    for profile in WINNERS:
        direct = accepted(kit, result, profile, profile, source)
        received = accepted(kit, result, profile+"-packed", profile, packed)
        for key in ("circuit.json", "layout.json", "image.bit"):
            require(direct[key] == received[key], (profile, key, "package transfer"))
        accepted(kit, result, profile+"-tight", profile, packed, period=315)
        diagnostic = deliver(kit, profile+"-late", profile, packed, period=314,
                             failure="no eligible candidate")
        bad = json.loads(diagnostic.splitlines()[-1].removeprefix("E_IMPLEMENT: no eligible candidate: "))
        require(not ranking(bad, profile, 314), "expected empty frontier")
        witness, = [row for row in bad["candidates"] if row["key"] == bad["witness"]]
        require(identify(witness) == "CPP" and witness["worst_slack_ps"] == "-1", "timing witness")
        violations[profile] = dict(site="C", passes=2, slack_ps=-1)

    best = bytes.fromhex(runs["timing-3"]["image"])
    result["image_faults"] = image_faults(best)
    modified = accepted(kit, result, "and", "timing-3", source, operation="and")
    require(modified["image.bit"][:8] == best[:4] + b"\x88\x88" + best[6:8], "logic escaped its site")

    # Keep every wire; reserve only the competing resource. A borrowed
    # table cannot double as a logic site, even at a different address.
    faults = result["device_faults"] = {}
    for pool in "ABC":
        raw = edit(DEVICE, 'name="clk", mode="reference"', f'name="clk", mode="reference", claims={{{pool}=1}}')
        deliver(kit, "reserve-"+pool, "timing-3", {SOURCE: raw}, period=315,
                failure="no eligible candidate")
        faults["reserved-"+pool] = "no eligible candidate"

    broken = edit(DEVICE, "writes = [{bit=53,value=true}]", "writes = [{bit=52,value=false}]")
    deliver(kit, "cut", "timing-3", {SOURCE: broken}, failure="configuration bit 52")
    faults["cut"] = "configuration bit 52"

    # Make the carrier faithfully program the wrong identity function.
    wrong = DEVICE
    for bit in range(16):
        if bool(bit & 1) != bool(bit & 2):
            wrong = edit(wrong, f"{{bit={bit},value={json.dumps(bool(bit & 1))}}}",
                         f"{{bit={bit},value={json.dumps(bool(bit & 2))}}}")
    files, _ = deliver(kit, "wrong-axis", "timing-3", {SOURCE: wrong}, period=315)
    faults["axis"] = expect_error("a truth", decode, files["image.bit"], "xor")

    # A real mistake in the device data can undercharge a route even
    # though timing, topology and the entire delivered image still agree.
    free = edit(DEVICE, "claims = {B=1}\n", "")
    files, report = deliver(kit, "free", "timing-3", {SOURCE: free}, period=315)
    require(files["image.bit"] == best, "test requires the same bytes")
    faults["uncharged"] = expect_error("occupancy", ranking, report["optimization"], "timing-3", 315)
    restored = accepted(kit, result, "restore", "timing-3", source)
    require(restored["image.bit"] == best, "failed restoration")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("xumi", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    args.out.mkdir()
    result = dict(revision=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                  status="failed", model="synthetic", hardware="not_run")
    try:
        cases(Kit(args.xumi, args.out, "interpreter"), result)
        result["status"] = "pass"
    except Exception as error:
        result["failure"] = str(error)
        raise
    finally:
        emit(args.out / "report.json", result)


if __name__ == "__main__":
    main()
