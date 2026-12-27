"""Recreate a two-column receipt test from a frozen specification."""
from hashlib import sha256
from pathlib import Path

from ..rtl_map.audit import require
from ..stage13.cases import Case
from ..stage5.runner import edit
from .oracle import rows, FAULTS

HERE = Path(__file__).parent.resolve()
SEAL = "444bff68d0171240749f4c953ab2a7acf1585cf260657d10b138a51e18700d91"
MODES = ("ordinary", "native")


def sealed():
    manifest = (HERE / "SHA256SUMS").read_bytes()
    require(sha256(manifest).hexdigest() == SEAL, "invalid registration")
    want = "".join(sha256((HERE / p).read_bytes()).hexdigest() + "  " + p + "\n"
                   for p in ("contract.md", "oracle.py"))
    require(manifest == want.encode(), "test or oracle changed")


def case(a, b):
    w = a + b
    return Case("Ledger", dict(A=a, B=b),
                dict(clk=1, rst=1, cancel=1, count=a, rate=b, diff=a, pnl=b, receipt=3, offer=1, take=1),
                dict(available=1, present=1, gross=w, adjust=w, tag=3, balance=w+1),
                [(r["inputs"], r["expect"], r["before"]) for r in rows(a, b)],
                3*w + 5)


def inject(design, mode, fault):
    src = (HERE / mode / "Ledger.xdl").read_text()
    if not fault:
        return src, None
    a, b = design.params.values()
    w = a + b
    gross, adjust = ("umul(", "smul(") if mode == "native" else ("XUnsignedProduct", "XSignedProduct")
    index = FAULTS[fault]
    old, new, pin, actual = {
        "gross": (gross, adjust, "gross", 1),
        "adjust": (adjust, gross, "adjust", 2**a - 1),
        "high": ("store ? amount", "store ? cat(zero, slice(amount, W - 2, 0))", "gross",
                 (2**a - 1) * (2**b - 1) % 2**(w-1)),
        "extend": ("cat(bit_at(delta, W - 1), delta)", "cat(zero, delta)", "balance",
                   ((2**a - 1) * (2**b - 1) + 2**w - 1) % 2**(w+1)),
        "stall": ("store ? receipt", "offer ? receipt", "tag", 3),
        "cancel": ("occupied & take & !cancel", "occupied & take", "balance",
                   (2**a - 1) * (2**b - 1)),
    }[fault]
    text = edit(src, old, new)
    expected = design.vectors[index-1][1][pin]
    if fault == "high" and a == 1:
        require(expected == actual, "highest bit reachable at A=1")
        return text, None
    require(expected != actual, f"{fault}: indistinguishable")
    return text, (index, "after", pin, expected, actual)
