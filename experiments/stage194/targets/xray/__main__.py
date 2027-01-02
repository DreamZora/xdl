"""Read Xumi's actual Series-7 packets with the pinned upstream bitread."""
import argparse
from pathlib import Path
import subprocess

from experiments.evidence_output import new_report
from experiments.stage196.harness import emit
from .. import artix, xc7_bank
from ..common import Audit, REVISIONS, check
from ..xc7_transfer import WORDS, ecc


DESIGNS = ("key_filter", "peer_alarm", "line_store")
SIGNATURE = bytes.fromhex("aa995566")
WRITE_ID = bytes.fromhex("30018001")
ID = 0x0362D093
WRONG_ID = 0x0362C093
MASK = 0x1FFF


def tool(exe, image, dest, *, keep_ecc=True, reject_id=False):
    args = [exe, "--architecture=Series7", "--part_file=" + str(dest.parent / "part.yaml")]
    if keep_ecc:
        args.append("-C")
    proc = subprocess.run([*args, "-o", dest, image], capture_output=True, text=True, timeout=60)
    if reject_id:
        check("wrong ID exit", proc.returncode, 1)
        check("wrong ID diagnostic", proc.stderr.strip(), "Bitstream does not appear to be for this part")
        check("no frames accepted", dest.exists(), False)
        return proc.stderr.strip()
    if proc.returncode:
        raise ValueError(f"bitread failed on {image}: {proc.stderr[:600]}")
    count, = [s for s in proc.stdout.splitlines() if s.startswith("Number of configuration frames:")]
    check("bitread count", count, "Number of configuration frames: 5408")
    return dest.read_text(encoding="ascii").split()


def framing(stream, reference, inv):
    check("FDRI size", len(reference), inv.size)
    commands = stream.index(SIGNATURE) + len(SIGNATURE)
    header = bytes.fromhex("30004000") + (0x50000000 | (inv.size // 4)).to_bytes(4, "big")
    start = stream.index(header, commands) + len(header)
    check("word alignment", (start - commands) % 4, 0)
    check("ID writes", stream.count(WRITE_ID, commands, start), 1)
    at = stream.index(WRITE_ID, commands, start) + len(WRITE_ID)
    check("IDCODE", int.from_bytes(stream[at:at+4], "big"), ID)
    payload = stream[start:start+inv.size]
    check("packet data matches raw delivery", payload == reference, True)
    for i, pad in enumerate(inv.pads):
        check(f"region {i} padding", payload[pad:pad+808].count(0), 808)
    return at


def compare(tokens, inv, reference, *, original=None):
    # bitread prints one .frame line per physical address, then all 101
    # words. Never sort or deduplicate its output before comparison.
    check("frame tokens", len(tokens), len(inv.offsets) * 103)
    nonzero, changes = [], []
    with_ecc = 0
    for i, (far, offset) in enumerate(inv.offsets.items()):
        start = i * 103
        check(f"frame {i}", tokens[start:start+2], [".frame", f"0x{far:08x}"])
        words = tuple(int(token, 16) for token in tokens[start+2:start+103])
        code = words[50] & MASK
        check(f"ECC {far:08x}", code, ecc(words))
        expected = WORDS.unpack_from(reference, offset)
        if words != expected:
            index = next(j for j in range(101) if words[j] != expected[j])
            check(f"frame {far:08x} word {index}", words[index], expected[index])
        if any(words):
            nonzero.append(f"{far:08x}")
        with_ecc += int(code != 0)
        if original is not None:
            prior = WORDS.unpack_from(original, offset)
            if words != prior:
                for index, (a, b) in enumerate(zip(words, prior, strict=True)):
                    changed = (a ^ b) & (~MASK if index == 50 else 0xffffffff)
                    if changed:
                        changes.append((far, index, changed))
    summary = dict(frames=len(inv.offsets), words=len(inv.offsets) * 101,
                   nonzero_ecc=with_ecc, active_addresses=nonzero)
    if original is not None:
        check("valid transfer, wrong logic", changes, [(0x400122, 51, 1 << 15), (0x400123, 51, 1 << 15)])
        summary["changed_data"] = [dict(far=f"{far:08x}", word=n, xor=x) for far, n, x in changes]
    return summary


def controls(audit, exe, work, image, inv, reference, id_offset):
    damaged = bytearray(image.read_bytes())
    damaged[id_offset:id_offset+4] = WRONG_ID.to_bytes(4, "big")
    bad = work / "wrong-id.bin"
    bad.write_bytes(damaged)
    error = tool(exe, bad, work / "wrong-id.frames", reject_id=True)

    masked = tool(exe, image, work / "masked.frames", keep_ecc=False)
    first = next(far for far, offset in inv.offsets.items() if WORDS.unpack_from(reference, offset)[50] & MASK)
    audit.reject(f"ECC {first:08x}", 0, compare, masked, inv, reference)
    return dict(expected=f"{ID:08x}", actual=f"{WRONG_ID:08x}", diagnostic=error)


def exercise(images, work, audit, report):
    exe = work / "build/bitread"
    yaml = work / "part.yaml"
    yaml.write_bytes(audit.data("xray", f"artix7/{artix.PART}/part.yaml"))
    inv = xc7_bank.Inventory(xc7_bank.addresses(audit))
    labels = [f"{step}-{design}" for step in ("base", "edit") for design in DESIGNS]
    labels += ["mixed-line_store", *("restore-" + design for design in DESIGNS)]
    initial = {}
    for label in labels:
        report["checking"] = label
        suffix = Path(label) / "work/out/image.bit"
        image = images / suffix
        reference = (images.parent / "xc7-combined" / suffix).read_bytes()
        at = framing(image.read_bytes(), reference, inv)
        if label == "base-key_filter":
            report["wrong_id"] = controls(audit, exe, work, image, inv, reference, at)
        decoded = tool(exe, image, work / (label+".frames"))
        # CODE=9 is a valid transfer but the wrong answer for the original design.
        original = initial["key_filter"] if label == "edit-key_filter" else None
        details = compare(decoded, inv, reference, original=original)
        check("nonempty frame values", bool(details["active_addresses"]), True)
        report["decoded"][label] = details
        step, design = label.split("-", 1)
        if step == "base":
            initial[design] = reference
        elif step == "restore":
            check(f"restored {design}", reference == initial[design], True)
    del report["checking"]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("images", type=Path)
    cli.add_argument("work", type=Path)
    cli.add_argument("source")
    args = cli.parse_args()
    output = new_report(args.images / "xray.json")
    audit = Audit()
    report = dict(revision=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                  bitread=args.source, database=REVISIONS["xray"], part=artix.PART,
                  flags=["--architecture=Series7", "-C", "-o"], inputs=audit.inputs,
                  rejections=audit.rejections, decoded={}, status="failed")
    try:
        packages = ["g++", "cmake", "ninja-build", "libabsl-dev", "libgflags-dev", "libyaml-cpp-dev"]
        versions = subprocess.check_output(["dpkg-query", "-W", *packages], text=True)
        report["packages"] = dict(line.split("\t") for line in versions.splitlines())
        exercise(args.images, args.work, audit, report)
        report.update(status="pass", full_bitstream="not_run", timing="not_verified", board="not_run")
    except Exception as exc:
        report["failure"] = str(exc)
        raise
    finally:
        emit(output, report)


if __name__ == "__main__":
    main()
