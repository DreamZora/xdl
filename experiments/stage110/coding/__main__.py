"""Check separate Gray encoder/decoder pins, partial Xs and two consumers."""
import argparse
import json
from itertools import product
from pathlib import Path
from random import Random
import subprocess
from tempfile import TemporaryDirectory

from ...stage6a.oracle import vectors_text, verify_trace
from ...stage13.cases import Case
from ...stage22.hardware import replay
from ...stage78lang import require, word
from ...stage78lang.replay import interpreter
from ...stage80select import ternary, unpack
from ...stage97.components import FORMATS, LIB as OLD, compile_xumi
from ...stage97.components.select import outputs

HERE = Path(__file__).resolve().parent
WIDTHS = (*range(1, 9), 17, 64, 65, 129)


def parity(bits):
    return "x" if "x" in bits else str(bits.count("1") % 2)


def masks(width):
    if width <= 3:
        yield from ternary(2 * width)
        return
    rng = Random(width)
    mask = (1 << width) - 1
    values = (range(mask + 1) if width <= 8 else
              [0, mask, mask >> 1, *[1 << k for k in range(width)],
               *(rng.getrandbits(width) for _ in range(80))])
    for value in values:
        # A permutation for the other input ensures exhaustive coverage through W=8.
        yield word(value, width) + word(value ^ mask, width)
    for i in range(2 * width):
        bits = word(rng.getrandbits(2 * width), 2 * width)
        yield bits[:i] + "x" + bits[i + 1:]
    yield "x" * (2 * width)


def convert(width):
    for bits in masks(width):
        binary, gray = bits[:width], bits[width:]
        # Compute adjacent bit differences and every prefix parity independently.
        padded = "0" + binary
        encoded = "".join(parity(padded[i:i+2]) for i in range(width))
        decoded = "".join(parity(gray[:i+1]) for i in range(width))
        yield bits, encoded + decoded


def reflected(width):
    """Build the reflected code by mirroring, not from either DUT equation."""
    labels = [0]
    for i in range(width):
        labels += [(1 << i) | v for v in reversed(labels)]
    return labels


def qam(width):
    labels = reflected(width)
    n = len(labels)
    vectors = []
    for tx_i, tx_q in product(range(n), repeat=2):
        rx_i, rx_q = (tx_q + 1) % n, n - 1 - tx_i
        inputs = dict(tx_label=n * labels[tx_i] + labels[tx_q], rx_i=rx_i, rx_q=rx_q)
        want = dict(tx_i=tx_i, tx_q=tx_q, rx_label=labels[rx_i] * n + labels[rx_q])
        vectors.append((inputs, want))
    return Case("qam", {"W": width}, dict(tx_label=2*width, rx_i=width, rx_q=width),
                dict(tx_i=width, tx_q=width, rx_label=2*width), vectors)


def march(width):
    labels = reflected(width)
    ordinal = last = 0
    vectors = []
    n = len(labels)
    for k in range(2 * n + 16):
        rst = int(k in (0, 2 * n + 12))
        advance = int(k not in (4, n + 9))
        reverse = int(k > n + 4)
        fail = int(k <= n or k % 3 == 1)
        address = (k * 7 + 1) % n
        inputs = dict(rst=rst, advance=advance, reverse=reverse, fail=fail, bad_address=address)
        before = dict(address=labels[ordinal], last_failure=last)
        if rst:
            ordinal = last = 0
        else:
            if advance:
                ordinal = (ordinal + (-1 if reverse else 1)) % n
            if fail:
                last = labels.index(address)
        after = dict(address=labels[ordinal], last_failure=last)
        vectors.append((inputs, after, before))
    return Case("march", {"W": width}, dict(clk=1, rst=1, advance=1, reverse=1,
                fail=1, bad_address=width), dict(address=width, last_failure=width), vectors, 2*width)


def command(work, exe, name, width, lib, key):
    filename = name + ".xum"
    path = HERE / filename if lib else HERE / "explicit" / filename
    text = path.read_text().replace("import trial.coding", f"import {key}.coding")
    (work / filename).write_text(text)
    cmd = [exe, filename, "-P", f"W={width}"]
    if lib:
        cmd += ["--library-root", lib]
    return cmd


def test_pins(work, exe, width, lib, key):
    rows = list(convert(width))
    case = Case("convert", {"W": width}, dict(data_in=width, code_in=width),
                dict(code_out=width, data_out=width),
                [(unpack(dict(data_in=width, code_in=width), pins),
                  unpack(dict(code_out=width, data_out=width), want))
                 for pins, want in rows if "x" not in pins])
    cmd = command(work, exe, case.name, width, lib, key)
    (work / "known.jsonl").write_text(vectors_text(case))
    verify_trace(case, compile_xumi(work, *cmd, "--sim", "known.jsonl"))
    mixed = [(dict(clk=0, rst=0, payload=int(p.replace("x", "0"), 2),
                   mask=int("".join("1" if c == "x" else "0" for c in p), 2)), result)
             for p, result in rows if "x" in p]
    wrapped = command(work, exe, "masked", width, lib, key)
    trace = interpreter(work, wrapped, case.outputs, mixed)
    for (pins, want), item in zip(mixed, trace, strict=True):
        require("".join(item.values()) == want, (width, pins, want, item))
    return dict(known=len(case.vectors), partial=len(mixed), cost=outputs(work, cmd, case, rows))


def project(work, exe, case, lib, key):
    cmd = command(work, exe, case.name, case.params["W"], lib, key)
    meta = json.loads(compile_xumi(work, *cmd, "--emit", "netmap"))
    graph = {symbol: {k: v["definition"] for k, v in unit["instances"].items()}
             for symbol, unit in meta["definitions"].items()}
    if lib:
        children = {Path(unit["source"]) for symbol, unit in meta["definitions"].items()
                    if symbol != case.name}
        require(children == {lib / key / (name + ".xum") for name in
                             ("binary_to_gray", "gray_to_binary")}, children)
    vectors = work / "vectors.jsonl"
    vectors.write_text(vectors_text(case))
    verify_trace(case, compile_xumi(work, *cmd, "--sim", vectors))
    costs = {}
    for fmt in FORMATS:
        dest = work / fmt
        dest.mkdir()
        text = compile_xumi(work, *cmd, "--emit", fmt)
        costs[fmt] = replay(dest, case, graph, fmt, text, None, case.state_bits)
    if not lib:
        return dict(cost=costs)
    path = work / cmd[1]
    text = path.read_text()
    term, wrong, pin = (("rx_i)", "rx_q)", "rx_label") if case.name == "qam" else
                        ("gray = bad_address", "gray = ordinal", "last_failure"))
    require(text.count(term) == 1, term)
    path.write_text(text.replace(term, wrong))
    error = compile_xumi(work, *cmd, "--sim", vectors, error="E_MISMATCH:")
    require(f"signal={pin} " in error, error)
    path.write_text(text)
    verify_trace(case, compile_xumi(work, *cmd, "--sim", vectors))
    return dict(cost=costs, fault=error.split("E_MISMATCH: ")[1].split(" inputs=")[0])


def boundaries(work, exe, lib, key):
    cmd = command(work, exe, "convert", 65, OLD, "trial")
    old = compile_xumi(work, *cmd, "--emit", "ir", error="E_CONSTRAINT:")
    require("W <= 64" in old and "convert.decoder" in old, old)
    cmd = command(work, exe, "convert", 0, lib, key)
    compile_xumi(work, *cmd, "--emit", "ir", error="E_PARAM:")
    cmd = command(work, exe, "convert", 66, lib, key)
    compile_xumi(work, *cmd[:-2], "--emit", "ir", error="E_IMPORT:")
    result = subprocess.run([*cmd, "--emit", "ir"], cwd=work, text=True,
                            capture_output=True, check=True, timeout=30)
    require(result.stderr.count("NOTICE N_UNVERIFIED_PARAMS:") == 2 and
            all("convert." + name in result.stderr for name in ("encoder", "decoder")),
            result.stderr)
    return {"legacy_65": "E_CONSTRAINT", "zero": "E_PARAM", "missing_root": "E_IMPORT",
            "untagged_66": "N_UNVERIFIED_PARAMS x2"}


def run(exe, lib, key):
    pins, consumers = {}, {}
    with TemporaryDirectory() as temp:
        work = Path(temp)
        limits = boundaries(work, exe, lib, key)
        for w in WIDTHS:
            pins[w] = test_pins(work, exe, w, lib, key)
    for case in (qam(3), qam(4), march(5), march(8)):
        group = dict(samples=len(case.vectors))
        for name, root, prefix in (("explicit", None, None), ("old", OLD, "trial"),
                                   ("generated", lib, key)):
            with TemporaryDirectory() as temp:
                group[name] = project(Path(temp), exe, case, root, prefix)
        consumers[case.key] = group
    return dict(limits=limits, pins=pins, consumers=consumers)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--standard", type=Path, help="use an explicit std.coding root")
    args = parser.parse_args()
    lib, key = (args.standard.resolve(), "std") if args.standard else (HERE / "lib", "trial")
    print(json.dumps(run(args.compiler.resolve(), lib, key), indent=2, sort_keys=True))
