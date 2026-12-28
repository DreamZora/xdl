"""Shared timing report units, identifiers and provenance tokens."""

from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from math import isfinite
import json
import re
import struct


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


def binary32(value):
    return struct.unpack("=f", struct.pack("=f", value))[0]


def check_times(text, reported, mode, status, where, *, code="E_SLACK"):
    """Check seconds before OpenSTA's separate single-precision ns conversions."""
    rows = re.findall(r"^PATH_SECONDS(?: (.*))?$", text, re.M)
    require(len(rows) == 1 and len(rows[0].split()) == 3, code, where)
    try:
        values = tuple(map(float, rows[0].split()))
        require(all(isfinite(x) and binary32(x) == x for x in values), code, where)
        # OpenSTA 2.0.17 converts each time separately, with a float ns scale.
        for value, field in zip(values, reported, strict=True):
            rendered = format(binary32(value / binary32(1e-9)), ".6f")
            require(field == rendered, code, f"{where}: expected {rendered}, got {field}")
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"{code}: {where}: inconsistent path times") from exc
    arrival, required, slack = values
    delta = required - arrival if mode == "max" else arrival - required
    # Reproduce a single float subtraction even for long periods. Derived
    # clock paths can also include offset arithmetic before subtraction.
    consistent = binary32(delta) == slack
    require((consistent or abs(slack - delta) <= 2e-15) and status == ("VIOLATED" if slack < 0 else "MET")
            and (fs(reported[2]) < 0) == (slack < 0), code, where)
