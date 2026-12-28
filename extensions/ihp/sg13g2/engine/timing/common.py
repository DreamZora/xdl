"""Shared timing report units, identifiers and provenance tokens."""

from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
import re


def require(condition, code, detail):
    if not condition:
        raise ValueError(f"{code}: {detail}")


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value),
            "E_NAME", value)
    return value


def ns(value):
    """Reject any precision loss at the six-decimal report boundary."""
    exact = Fraction(value)
    if (exact * 10**6).denominator != 1:
        raise ValueError(f"precision loss in {value} ns")
    return format(Decimal(exact.numerator) / Decimal(exact.denominator), "f")


def fs(number):
    scaled = Decimal(number) * 1_000_000
    if scaled != int(scaled):
        raise ValueError("sub-femtosecond report")
    return int(scaled)


def identity(value):
    # The token in the Tcl script and transcript uses compact, sorted JSON.
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()
