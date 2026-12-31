"""Public 8b and N3 traces. Mutate only observation records, never the DUT."""

from hashlib import sha256
import json
from pathlib import Path

from ...conv.oracle import corpus
from ...conv.project import OUTPUTS, materialize
from ...stage8b.simulation.runner import corpus_digest
from ...stage8b.storage.oracle import Case, word
from ...syntax.check_ram import select_mode
from ..banks import RAM
from .observe import observe, project

ROOT = Path(__file__).resolve().parents[2]


def storage(work, binary):
    case = Case("read_new", 8, 3)
    source, rows = select_mode(RAM.read_text(), case.mode), case.rows()
    previous = json.loads((ROOT / "stage8b/simulation/results.json").read_text())
    saved = previous["configs"][case.name]
    if corpus_digest(source, case.params, rows) != saved["corpus_sha256"]:
        raise ValueError("8b fixture drift")
    # Reproduce the exact command and source inventory in the archived trace.
    path = work / f"{case.top}.xdl"
    path.write_text(source)
    cmd = [str(binary), path.name, "-P", f"W={case.width}", "-P", f"D={case.depth}"]
    return cmd, rows, case.ports[1]


def mixed(work, binary):
    cmd = materialize(work, binary)
    previous = json.loads((ROOT / "conv/results.json").read_text())
    if sources(work) != previous["sources"]:
        raise ValueError("N3 source drift")
    rows, _ = corpus(quick=True)
    if len(rows) != 2236:
        raise ValueError("expected the entire mixed layer")
    for row in rows:
        for phase in ("before", "after"):
            pins = row[phase]
            if pins is not None:
                row[phase] = {k: word(v, (1 << OUTPUTS[k]) - 1) for k, v in pins.items()}
    return cmd, rows, OUTPUTS


def sources(work):
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(work.glob("*.xdl"))}


def coverage(ref, widths):
    counts = dict(known=0, partial=0, unknown=0)
    for event in ref:
        if event is not None:
            for pin, value in event.items():
                mask = value["known"]
                full = (1 << widths[pin]) - 1
                counts["unknown" if mask == 0 else "known" if mask == full else "partial"] += 1
    return counts


# (name, event, pin, replacement, expected lost / gained / changed, default hit)
def faults(name, ref):
    if name == "storage":
        if ref[3]["q"] != word(0, 0) or ref[5]["q"] != word(85, 85):
            raise ValueError("8b fault anchors moved")
        yield "hidden_flip", 6, "q", word(84, 85), (0, 0, 1), False
        yield "lost_bit", 6, "q", word(84, 84), (1, 0, 0), False
        yield "invented_zero", 6, "q", word(85, 87), (0, 2, 0), False
        yield "zero_fill", 4, "q", word(0, 255), (0, 255, 0), True
    else:
        high = 1 << 511
        partial = ref[41]["partial"]["value"]
        full = (1 << 512) - 1
        if not partial or ref[248]["out_value"] != word(128, 255):
            raise ValueError("mixed fault anchors moved")
        yield "wide_flip", 42, "partial", word(partial ^ high, full), (0, 0, high), True
        yield "wide_lost", 42, "partial", word(partial & ~high, full ^ high), (high, 0, 0), True
        yield "before_flip", 249, "out_value", word(0, 255), (0, 0, 128), True
    # Both observers must ignore a well-formed value before the first reset.
    pin, full = ("q", 255) if name == "storage" else ("ready_in", 1)
    yield "unscored", 1, pin, word(1, full), None, False


def inject(payload, event, pin, value):
    lines = payload.splitlines()
    record = json.loads(lines[event - 1])
    record["after"][pin] = value
    lines[event - 1] = json.dumps(record).encode()
    return b"\n".join(lines) + b"\n"


def check_faults(name, replies, ref, widths):
    results = {}
    for fault, event, pin, word_, masks, plain_hit in faults(name, ref):
        out = {}
        for kind, payload in replies.items():
            detailed = kind == "bits"
            value = word_ if detailed else project(word_, widths[pin])
            changed = inject(payload, event, pin, value)
            diff = observe(changed, ref, widths, detailed)
            expected = masks is not None if detailed else plain_hit
            if bool(diff) != expected or diff and (diff["event"], diff["pin"]) != (event, pin):
                raise ValueError(f"{kind} {fault}: unexpected fault result {diff}")
            if diff and detailed and tuple(diff[k] for k in ("lost", "gained", "changed")) != masks:
                raise ValueError(f"{fault}: wrong diagnosis {diff}")
            out[kind] = diff
        results[fault] = dict(event=event, pin=pin, scored=masks is not None,
                              replacement=word_, **out)
    return results
