"""Recheck the development binary against the independent project and session oracles."""
from collections import Counter
from pathlib import Path

from xumi_tools.coverage import decode, require
from .. import RECEIPT
from ..build import FINAL as PRODUCTION_RECEIPT
from ... import stage86latef as late, stage87long as long
from ...stage83legacy import read
from ...stage86editor import review as editor
from ...stage86edges import fingerprint
from ...stage86edits import RC2
from ...stage86joint import __main__ as joint
from ...stage86revision.verify import STREAMS
from ...stage86rollback import REFERENCE
from ...stage87long.__main__ import trend
from ...stage90resident import fingerprint as editor_hash
from . import dense

ARCHIVE = Path(__file__).with_name("results.json.gz")
FINAL = ARCHIVE.parent / "production" / ARCHIVE.name


def receipt_for(production):
    return read(PRODUCTION_RECEIPT if production else RECEIPT)


def check_edits(data):
    # References bind the ordered input files and the exact hot and cold frames.
    require(fingerprint(data["rollback"]) == REFERENCE, "rollback streams")
    require(fingerprint(data["nested"]) == late.REFERENCE, "late subtree streams")
    require(data["locks"] == read(late.ARCHIVE)["locks"]["first"], "changed lock or failed update")
    require(data["revision"] == STREAMS, "batch or overlay replies")
    old = read(editor.RESULTS)
    checked = editor.review(old)
    require(data["editor"] == editor_hash(old["shared"]), "PipeAdd report")
    return checked


def check_long(data, compiler):
    paired, copy = data["paired"], data["isolated"]
    require(copy["compiler"] == compiler and copy["source"] != copy["copy"], "isolated file")
    result = dict(paired=trend(paired), isolated=trend(copy["samples"], split=True))
    for group in result.values():
        group["max_growth_pct"] = max(c["growth_pct"] for c in group["changes"].values())
    dirty = [row["memory"]["dirty"] for row in copy["samples"]]
    result["isolated"]["dirty_kib"] = [min(dirty), max(dirty)]
    counts = Counter()
    observations = plan_hits = 0
    for (i, step), row, other in zip(long.schedule(), paired, copy["samples"], strict=True):
        packet = long.packet(i, step)
        expected = long.hashes(*packet)
        require(row["hashes"] == expected and other["reply"] == expected[2],
                ("session inputs or replies", i, step.name))
        reply = decode(packet[2])
        if step.fault:
            counts[reply["diagnostic"]["code"]] += 1
            observations += len(reply.get("trace", []))
        elif step.source_only:
            counts["sources"] += 1
        else:
            counts["simulation"] += 1
            observations += len(reply["trace"]) - 1
            plan_hits += reply["plan_reused"]
    return dict(result, requests=len(paired), outcomes=dict(counts), observations=observations,
                plan_hits=plan_hits)


def check_joint(data, compiler):
    expected = joint.reference()
    expected["serial"] = joint.keys.expected_serial(expected["serial"], data["cases"], compiler)
    require(data["checks"] == joint.proofs(expected), "system, recovery or SerialPort mismatch")
    hardware = expected["serial"]["hardware"]
    require(data["hardware"] == hardware, "hardware traces")
    return dict(cross=sum(map(len, expected["cross"]["suites"].values())),
                hardware=sum(2 * len(row["outputs"]) for row in hardware.values()))


def review(data, *, production=False):
    receipt = receipt_for(production)
    require(data["build"] == receipt and receipt["programs"]["A"] == RC2
            and data["tools"] == joint.serial.UNIT_TRAVERSAL, "wrong build or tools")
    compiler = receipt["programs"]["B"]
    return dict(edits=check_edits(data["edits"]), joint=check_joint(data["joint"], compiler),
                dense=dense.verify(data["dense"], compiler),
                session=check_long(data["session"], compiler))
