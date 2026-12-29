"""Frozen selective dictionary update and independent follow-up specializations."""
from pathlib import Path
import json
import subprocess
from unittest.mock import patch

from . import oracle as o

HERE = o.HERE
ORIGINAL = "5f5fe6a3"
PACKAGE = "4cb40083ee537ba56fbcafa74145e2d876aa5326794d467723808baf97f1deae"
SOURCES = {"XMaskMerge.xdl": "mask/optimization/std/XMaskMerge.xdl", "bits.xdl": "candidate/std/bits.xdl"}
WIDTHS = (73, 32, 61)
TOP = "PatchDirectory"


def check(value, label):
    if not value:
        raise ValueError(label)


def pinned(rev, path):
    return subprocess.check_output(["git", "show", rev+":experiments/stage92/"+path], cwd=HERE)


def seal():
    original = pinned(ORIGINAL, "maskhold/seal.json")
    check(original == (HERE/"seal.json").read_bytes(), "changed seal")
    fields, _ = o.freeze()
    check(fields == json.loads(original), "mismatch against the hidden task")
    return fields


def source(style):
    base = (HERE/o.BASE).read_text()
    if style == "inline":
        return base
    text = o.replace(base, o.SUBSTITUTE)
    if style == "logical":
        return 'import std.bits as Bits\n' + o.replace(text, ("= XMaskMerge[", "= Bits.XMaskMerge["))
    check(style == "candidate", "unknown source")
    return text


def workload(width):
    check(width in WIDTHS, "unsupported specialization")
    # Keep the original oracle byte-for-byte unchanged. For the two disclosed
    # follow-ups only, bind the same generator to the requested word length.
    high = 1 << (width-1)
    with patch.multiple(o, W=width, HIGH=high, ALL=2*high-1):
        rows, counts = o.vectors()
        faults = o.expected_faults(rows)
    edits = dict(o.MUTANTS)
    edits["upper"] = (edits["upper"][0], f"let select_bits = patch_bits & {high-1}")
    vectors = "".join(o.encode(row)+"\n" for row in rows)
    trace = [dict(sample=i, before=row.get("before"), after=row["expect"])
             for i, row in enumerate(rows, 1)]
    return rows, counts, faults, edits, vectors, trace


def command(work, args, code=0):
    p = subprocess.run(args, cwd=work, text=True, capture_output=True, timeout=90)
    if p.returncode != code:
        raise ValueError((args, p.returncode, p.stderr[:850], p.stdout[-240:]))
    return p


def require_notice(stderr, width, style):
    required = style != "inline" and width != 32
    if not required:
        check(not stderr, stderr[:320])
        return
    check(stderr.count("NOTICE N_UNVERIFIED_PARAMS:") == 1 and len(stderr.strip().splitlines()) == 1
          and 'XMaskMerge {"W": '+str(width)+'} at PatchDirectory.edit' in stderr,
          "wrong declared parameter coverage: "+stderr[:300])


def call(style, width):
    extra = {"inline": [], "candidate": ["--lib", "std/XMaskMerge.xdl"],
             "logical": ["--library-root", "."]}[style]
    return [o.BASE, *extra, "-P", f"W={width}"]
