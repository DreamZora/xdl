"""Run combinational communication checks against independent codewords and residues."""

import argparse
from itertools import product
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from zlib import crc32

from experiments.stage6a.oracle import _samples, vectors_text, verify_trace
from experiments.stage13.cases import Case
from experiments.stage78lang import require
from experiments.stage96.runner import session
from experiments.stage97.components import FORMATS, compile_xumi
from experiments.stage97.additions.routing.__main__ import hardware
from . import ecc


HERE = Path(__file__).resolve().parent
LIB = HERE / "lib"
TRIAL = LIB / "trial"
MAC = HERE.parents[2] / "examples/mac_frames/CrcByte.xum"


def reverse(x, width):
    return int(f"{x:0{width}b}"[::-1], 2)


def divide(seed, payload, count, poly, width):
    """Divide the complete message polynomial, independently of the bit pipeline."""
    value = (seed << count) ^ (payload << width)
    generator = (1 << width) | poly
    while value.bit_length() > width:
        value ^= generator << (value.bit_length() - width - 1)
    return value


def chunks(w, n, order):
    rows = []
    rng = Random(110)
    counts = range(1 << n.bit_length())
    if w <= 3:
        cases = product(range(1 << w), range(1 << n), counts, range(1 << w))
    else:
        cases = ((rng.getrandbits(w), rng.getrandbits(n), count, rng.getrandbits(w))
                 for count in counts for _ in range(8))
    for seed, word, count, poly in cases:
        inputs = dict(residue=seed, data_in=word, count=count, poly=poly)
        if count > n:
            result = seed
        elif order == 1:
            result = divide(seed, word >> (n - count), count, poly, w)
        else:
            result = reverse(divide(reverse(seed, w), reverse(word, n) >> (n - count),
                                    count, reverse(poly, w), w), w)
        rows.append((inputs, dict(result=result, valid=int(count <= n))))
    return Case("crc_chunk", dict(W=w, N=n, ORDER=order),
                dict(residue=w, data_in=n, count=n.bit_length(), poly=w), dict(result=w, valid=1), rows)


def examples():
    for width in (1, 7, 8, 65, 129):
        mask = (1 << width) - 1
        data = range(mask + 1) if width <= 8 else [0, mask, *(1 << i for i in range(width))]
        rows = [(dict(data_in=x), dict(even=x.bit_count() % 2, odd=1-x.bit_count() % 2)) for x in data]
        yield Case("parity", dict(W=width), dict(data_in=width), dict(even=1, odd=1), rows)
    for w, n in [(1, 1), (3, 3), (8, 8), (16, 13), (65, 5)]:
        for order in (1, 2):
            yield chunks(w, n, order)

    # The original MAC and the generic implementation use identical pins.
    rows = []
    for initial in [0, 0xFFFFFFFF, 0x01234567]:
        carry = initial
        for octet in b"123456789" + bytes(range(256)):
            previous = carry
            carry = crc32(bytes([octet]), previous)
            rows.append((dict(crc_in=previous ^ 0xFFFFFFFF, octet=octet),
                         dict(result=carry ^ 0xFFFFFFFF)))
    for name in ("CrcByte", "frame_byte"):
        yield Case(name, {}, dict(crc_in=32, octet=8), dict(result=32), rows)

    rows = []
    for seed, payload in product((0, 0xFFFF, 0x1D0F), (0, 8191, *(1 << i for i in range(13)))):
        prefix = divide(seed, payload >> 5, 8, 0x1021, 16)
        result = divide(seed, payload, 13, 0x1021, 16)
        for ignored in range(8):
            rows.append((dict(seed=seed, payload=payload * 8 + ignored),
                         dict(prefix_crc=prefix, split_crc=result, whole_crc=result)))
    yield Case("fragments", {}, dict(seed=16, payload=16),
               dict(prefix_crc=16, split_crc=16, whole_crc=16), rows)

    encoder, decoder = ecc.cases()
    yield encoder
    yield decoder
    rows = []
    for data, word in enumerate(ecc.WORDS):
        for flips in range(256):
            received = word ^ flips
            expected = ecc.nearest(received)
            rows.append((dict(data_in=data, flips=flips),
                         dict(word=word, odd_errors=flips.bit_count() % 2, **expected)))
    yield Case("link", {}, dict(data_in=4, flips=8),
               dict(word=8, odd_errors=1, **decoder.outputs), rows)


def run(work, case, exe, jit):
    if case.name == "CrcByte":
        top = MAC
    elif case.name in ("link", "fragments", "frame_byte"):
        top = HERE / (case.name + ".xum")
    else:
        top = TRIAL / (case.name + ".xum")
    vectors = work / "vectors.jsonl"
    vectors.write_text(vectors_text(case))
    request = dict(version=1, top=str(top), library_roots=[str(LIB)], params=case.params,
                   emit=[*FORMATS, "netmap"], sim=str(vectors))
    cold, warm = session(work, exe, [request, request])
    require(cold["ok"], cold.get("diagnostic"))
    require(warm["ok"] and warm["plan_reused"] and not warm["rebuilt"], case.key)
    for field in ("artifacts", "trace"):
        require(cold[field] == warm[field], (case.key, field))
    verify_trace(case, "\n".join(map(json.dumps, cold["trace"])))
    artifacts = cold["artifacts"]
    defs = artifacts["netmap"]["definitions"]
    for member in defs.values():
        path = Path(member["source"])
        require(path == top or path.parent == TRIAL, path)
    result = dict(samples=len(case.vectors), definitions=len(defs))
    if jit:
        cmd = [jit, top, "--library-root", LIB, "--sim", vectors, "--engine", "orc"]
        for name, value in case.params.items():
            cmd.extend(("-P", f"{name}={value}"))
        if case.inputs.get("data_in", 0) > 128:
            compile_xumi(work, *cmd, error="E_TARGET: LLVM ORC supports values up to 128 bits")
            result["orc"] = "E_TARGET"
        else:
            trace = compile_xumi(work, *cmd).splitlines()
            count = len(case.vectors)
            require(json.loads(trace.pop()) == dict(status="ok", engine="orc", samples=count,
                                                     checked=count), case.key)
            _samples(case, trace)
            result["orc"] = count
    for fmt, reader in FORMATS.items():
        cost = hardware(work, case, fmt, reader, artifacts[fmt])
        require(cost["flops"] == 0, cost)
        result[fmt] = cost
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--jit", type=Path)
    args = parser.parse_args()
    exe = args.compiler.resolve()
    results = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        compile_xumi(work, exe, TRIAL / "parity.xum", "-P", "W=0", error="E_PARAM: expected positive W")
        compile_xumi(work, exe, TRIAL / "crc_chunk.xum", "-P", "ORDER=3",
                    error="E_CONSTRAINT: ORDER <= 2")
        compile_xumi(work, exe, HERE / "frame_byte.xum", error="E_IMPORT: unbound library trial.integrity")
        for case in examples():
            results[case.key] = run(work, case, exe, args.jit and args.jit.resolve())
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
