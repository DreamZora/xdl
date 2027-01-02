"""Check uncompressed SX120F transport with Mistral, without assuming a bootable device."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tomllib

from experiments.evidence_output import save_report
from experiments.stage196.harness import Kit, PACK, SOURCE, emit
from . import cv_bank as raw, cv_periphery as pins, cv_transport as cram
from . import cv_logic as logic, cv_logic_link as link, cv_select, cyclone
from .common import Audit, REVISIONS, check

HERE = Path(__file__).with_name("cv-options")
OFFSET = 53_851_552
ORAM = 1020
TAIL = ORAM + pins.SIZE
SIZE = TAIL + 616
STAMP = 0xffffffff
PACKETS = 13


def address(strip, bit):
    return OFFSET + bit * 32 + (strip ^ 7)


def read_options(image, user=STAMP):
    check("length", len(image), SIZE)
    check("sync", image[:128] == b"\xff"*128 and image[128:132] == b"j"*4, True)
    check("ORAM gap", image[292:294].hex(), "0000")
    check("ORAM checksum", image[294:296].hex(), cram.modbus(image[132:294]).hex())
    check("ORAM fill", image[296:ORAM] == b"\xff"*724, True)
    check("postamble", image[TAIL:TAIL+190] == b"\xec\x64" + bytes(188), True)
    check("postamble checksum", image[TAIL+190:TAIL+192].hex(), cram.modbus(image[TAIL:TAIL+190]).hex())
    marker = TAIL+192
    check("marker", image[marker:marker+10] == b"\xae\xfb" + bytes(8), True)
    check("marker checksum", image[marker+10:marker+12].hex(), cram.modbus(image[marker:marker+10]).hex())
    check("trailing fill", image[marker+12:] == b"\xff"*412, True)
    # Each on-wire 32-bit value is one row, not one strip.
    rows = [int.from_bytes(image[i:i+4], "big") for i in range(132, 292, 4)]
    strips = [sum((word >> n & 1) << i for i, word in enumerate(rows)) for n in reversed(range(32))]
    length = ((strips[4] & 127) << 25) | (strips[5] >> 15)
    check("length option", length, len(image)*8 - 2437)
    check("uncompressed", strips[6] >> 35 & 1, 1)
    check("variant byte", strips[6] >> 19 & 255, 2)
    check("user code", strips[7] >> 8, user)
    check("order code", strips[6] >> 27 & 255, 0x80)
    check("SPI clock code", strips[0] >> 7 & 7, 1)
    return strips


def inspect(kit, pack, name, image, values=None, error=None):
    args = [arg for p in values or () for arg in ("--bit", str(p))]
    observed = kit.command(kit.out/("read-"+name), {**pack, "image.bit": image},
                           "device", "inspect", "data", "--image", "image.bit", *args,
                           reject=["E_DEVICE_INSPECT", error] if error else [])
    if error:
        return observed
    check("streams", observed["image"], dict(bytes=SIZE, packets=PACKETS, trimmed_bytes=0, skipped=0))
    for (p, value), item in zip(values.items(), observed["matches"], strict=True):
        check("read option", (item["bit"], item["value"], item["sent"]), (p, bool(value), True))
    return len(observed["matches"])


def reference(src, codec, out, user):
    models = (src/"data/models.txt").read_text().splitlines()
    model, = [s for s in models if s.startswith("model "+cyclone.PART+" ")]
    variant, = [s for s in models if s.startswith("variant se120b ")]
    check("model", " v:se120b pkg:u23 " in model and " die:sx120f idcode:2d02 " in variant, True)
    table = (src/"data/opt-mux.txt").read_text().splitlines()
    fields = {s[1]: s[3:] for s in map(str.split, table) if s and s[0] == "g"}
    check("option strip", fields["idcode"], [f"6.{n}" for n in range(19, 27)])
    check("compression", fields["compression_dis"], ["6.35"])
    check("user strip", fields["jtag_id"], [f"7.{n}" for n in range(8, 40)])
    # Build a separate, empty control from the declared options. Its core
    # contents are not a template, nor are they available to the producer.
    text = f"m {cyclone.PART}\no COMPRESSION_DIS 1\n"
    if user != STAMP:
        text += f"o JTAG_ID {user:08x}\n"
    source = out/f"control-{user:08x}.bt"
    save_report(source, text)
    dest = source.with_suffix(".rbf")
    subprocess.run([codec, "comp", source, dest], check=True, timeout=120)
    control = dest.read_bytes()
    strips = read_options(control, user)
    return strips, control[:ORAM], control[TAIL:]


def faults(kit, audit, data, image):
    failures = {}
    for name, offset, message in (
        ("sync", 128, "invalid or truncated frame"),
        ("ORAM gap", 293, "invalid or truncated frame"),
        ("ORAM checksum", 294, "invalid check field at byte"),
        ("ORAM fill", 296, "invalid or truncated frame"),
        ("postamble", TAIL, "invalid or truncated frame"),
        ("postamble checksum", TAIL+190, "invalid check field at byte"),
        ("marker", TAIL+192, "invalid or truncated frame"),
        ("marker checksum", TAIL+202, "invalid check field at byte"),
        ("trailing fill", SIZE-1, "invalid or truncated frame"),
    ):
        bad = bytearray(image)
        bad[offset] ^= 1
        wanted = bad[offset:offset+2].hex() if "checksum" in name else "0001" if name == "ORAM gap" else False
        audit.reject(name, wanted, read_options, bytes(bad))
        failures[name] = inspect(kit, data, name.replace(" ", "-"), bytes(bad), error=message)
    for label, short in (("truncated", image[:-1]), ("segment", image[ORAM:TAIL])):
        audit.reject("length", len(short), read_options, short)
        failures[label] = inspect(kit, data, label, short, error="invalid or truncated frame")
    # The peripheral reader validates the full combined segment, even
    # though it returns only the words of its first 43 pages.
    audit.reject("length", pins.SPAN, pins.pages, image[ORAM:ORAM+pins.SPAN])
    for name, strip, bit, wrong in (("uncompressed", 6, 35, 0), ("length option", 5, 15, 56055194),
                                    ("variant byte", 6, 19, 3), ("user code", 7, 8, STAMP-1)):
        bad = bytearray(image)
        bad[132 + bit*4 + strip//8] ^= 128 >> (strip % 8)
        bad[294:296] = cram.modbus(bytes(bad[132:294]))
        audit.reject(name, wrong, read_options, bytes(bad))
        failures[name] = inspect(kit, data, name.replace(" ", "-"), bytes(bad),
                                 {address(strip, bit): wrong & 1})
    return failures


def exercise(kit, audit, report, src, codec):
    root = kit.out.parent
    prior = root/"cv-periphery"
    revision = report["revision"]
    for name in ("cv-periphery", "cv-transport", "cv-bank"):
        measured = json.loads((root/name/"report.json").read_bytes())
        check(name, (measured["status"], measured["revision"]), ("pass", revision))
    tool_version = subprocess.check_output(["git", "-C", src, "rev-parse", "HEAD"], text=True).strip()
    check("upstream revision", tool_version, REVISIONS["mistral"].split("/")[-1])
    report.update(upstream=tool_version, full_length=SIZE, oram_bytes=ORAM, tail_bytes=SIZE-TAIL,
                  length_field=SIZE*8-2437, board="not_run", timing="not_verified",
                  complete_device="not_run", compression="disabled")
    source = (HERE/"device.toml").read_text()
    receipt = report["compile"] = kit.command(kit.out/"compile", {SOURCE: source},
                                              "device", "compile", "data", "--out", "out")
    data = {PACK: (kit.out/"compile/work/out/device.pir.json").read_bytes()}
    pack = json.loads(data[PACK])
    old_pack = json.loads((prior/"pack/work/out/device.pir.json").read_bytes())
    check("same graph", pack["graph"] == old_pack["graph"], True)
    check("same sites", pack["device"]["sites"] == old_pack["device"]["sites"], True)
    check("same data banks", pack["device"]["recipe"]["frames"][6:8] ==
          old_pack["device"]["recipe"]["frames"], True)
    check("full geometry", receipt["bits"], OFFSET + 1280)
    fields, idle = pins.reference(audit)[1:]
    _, suppressed = cram.zones(audit)
    mapping, reader = pins.core_oracle(root, revision)
    clk = json.loads((root/"cv-window.json").read_bytes())
    locations = {}
    local = logic.reference(audit, locations)
    table = {raw.bit(*p): logic.offset(p) for slot in locations["coordinates"].values()
             for row in slot.values() for p in row}
    base = pins.BINDING["pins"]
    cases = {"base": base, "shared-v11": base, "horizontal": dict(base, left_ref=link.REFS[1],
             right_ref=link.REFS[0]), "data": dict(base, west=link.SEND[0][1])}
    files = {name: pins.screen(kit, data, name, board, shared=name == "shared-v11")
             for name, board in cases.items()}
    for name, label in (("idle", "base-pair"), ("key9", "base-split_match"), ("key25", "edit-split_match")):
        files[name], _ = cram.deliver(kit, data, label, name)
    # Changing bit 0 of the JTAG user value is a data-only package edit.
    values = tomllib.loads(source)["ones"]
    values.remove(address(7, 8))
    changed = re.sub(r"^ones = \[.*?^\]", "ones = " + json.dumps(values), source, flags=re.M | re.S)
    files["user"] = pins.screen(kit, {SOURCE: changed}, "user", base)
    report["faults"] = faults(kit, audit, data, files["base"]["image.bit"])
    report["closed"] = pins.screen(kit, data, "closed", base, blocked=["clkpin0_to_sel2"],
                                    reject=["E_IMPLEMENT", "no verified implementation"])
    stale = source.replace("source = [53851552, 160]", "source = [53851552, 159]")
    report["omission"] = kit.command(kit.out/"missing", {SOURCE: stale}, "device", "compile", "data",
                                     "--out", "out", reject=["E_DEVICE_DATA", "unreferenced configuration bit"])
    files["restore"] = pins.screen(kit, data, "restore", base)
    for item in ("circuit.json", "layout.json", "image.bit"):
        check("rollback "+item, files["base"][item] == files["restore"][item], True)

    # No upstream control has yet been created. Compare exact bits, including
    # zero, and feed the external reader only verified, fixed-size images.
    controls = {user: reference(src, codec, kit.out, user) for user in (STAMP, STAMP-1)}
    runs = report["deliveries"] = []
    for name, products in files.items():
        image = products["image.bit"]
        user = STAMP-1 if name == "user" else STAMP
        strips = read_options(image, user)
        expected, head, tail = controls[user]
        check(name+" 32 strips", strips, expected)
        check(name+" ORAM", image[:ORAM] == head, True)
        check(name+" postamble", image[TAIL:] == tail, True)
        if name != "user":
            check(name+" package", json.loads(products["report.json"])["data_sha256"], receipt["data_sha256"])
        mid = image[ORAM:TAIL]
        outside = pins.pages(mid)
        core = cram.unpack(mid[pins.SPAN:], suppressed)
        record = dict(name=name, user=f"{user:08x}", oram_check=image[294:296].hex(),
                      end_checks=[image[TAIL+190:TAIL+192].hex(), image[TAIL+202:TAIL+204].hex()])
        if name in ("key9", "key25"):
            key = int(name[3:])
            label = "base-split_match" if key == 9 else "edit-split_match"
            check(name+" idle peripheral", mid[:pins.SPAN] ==
                  (prior/"idle/work/out/image.bit").read_bytes()[:pins.SPAN], True)
            check(name+" columns", mid[pins.SPAN:] ==
                  (root/"cv-transport"/label/"work/out/image.bit").read_bytes(), True)
            pins.selected(outside, fields, idle, {})
            observed = logic.decode(raw.extract(core, table, 60), 0, raw.PINS["split_match"], key, local)
            logic.reconcile(products, observed, 1)
            record.update(observed)
        else:
            example = name if name in cases else "idle" if name == "idle" else "base"
            check(name+" prior payload", mid == (prior/example/"work/out/image.bit").read_bytes(), True)
            if name == "idle":
                pins.selected(outside, fields, idle, {})
                ports = raw.PAIR
                paths = cv_select.replay(raw.extract(core, mapping, 19)[:4], clk["selectors"],
                                         clk["driver_inverted"], {ports["x"]: ports["a"], ports["y"]: ports["b"]})
                record.update(paths=paths, samples=64)
            else:
                sources = pins.selected(outside, fields, idle, {2: 0, 5: int(name != "shared-v11")})
                paths = reader.decode(raw.extract(core, mapping, 19), cases.get(name, base))
                record.update(sources=sources, origins=[sources[paths[t][0]] for t in link.CLOCKS], samples=16)
                for port, tap in zip(link.REFS, pins.TAPS, strict=True):
                    paths[tap] = [sources[port], tap]
                link.reconcile(products, paths)
        if name in ("base", "restore", "user"):
            levels = {address(s, p): word >> p & 1 for s, word in enumerate(expected) for p in range(40)}
            record["inspected"] = inspect(kit, data, name, image, levels)
        cycled = kit.out/(name+"-cycle.rbf")
        subprocess.run([codec, "cycle", cyclone.PART, kit.out/name/"work/out/image.bit", cycled],
                       check=True, timeout=120)
        check(name+" Mistral cycle", cycled.read_bytes() == image, True)
        record["round_trip"] = True
        runs.append(record)

    original, new = (files[k]["image.bit"] for k in ("base", "shared-v11"))
    changed = [i for i in range(ORAM, ORAM+pins.SPAN-2) if original[i] != new[i]]
    check("shared source data change", changed, [39808])
    report["shared_source_change"] = changed
    before, after = (files[k]["image.bit"] for k in ("key9", "key25"))
    touched = [i for i in range(cram.COLUMNS) if before[ORAM+pins.SPAN+i*916:ORAM+pins.SPAN+(i+1)*916]
               != after[ORAM+pins.SPAN+i*916:ORAM+pins.SPAN+(i+1)*916]]
    check("table columns", touched, [1509, 1519])
    report["table_columns"] = touched
    report["upstream_differences"] = {}
    for name, prefix, wanted in (("user", "base", ["oram 07.08: 1 -> 0"]),
                                 ("shared-v11", "base", ["pram 00.00056: 1 -> 0"])):
        paths = [kit.out/k/"work/out/image.bit" for k in (prefix, name)]
        lines = subprocess.check_output([codec, "diff", cyclone.PART, *paths], text=True, timeout=120).splitlines()
        check(name+" upstream difference", lines, wanted)
        report["upstream_differences"][name] = lines
    report.update(status="pass", restored=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("xumi", "out", "source", "codec"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    args.out.mkdir()
    audit = Audit()
    report = dict(revision=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                  inputs=audit.inputs, rejections=audit.rejections, status="failed")
    try:
        exercise(Kit(args.xumi, args.out, "interpreter"), audit, report, args.source, args.codec)
    except Exception as exc:
        report["failure"] = str(exc)
        raise
    finally:
        emit(args.out/"report.json", report)


if __name__ == "__main__":
    main()
