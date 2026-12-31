"""Signedness edit isolation, typed interface timing and unknown-bit checks."""
import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
from subprocess import PIPE, Popen
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report
from .check import BASE, PROBE, ARMS, HERE, ROOT, MAC, FORMATS, cli, run, cases, equal, trace, save
from experiments.stage91.types.check import signed


def names():
    legacy = HERE / "plain/Names.xdl"
    vectors = [(dict(data=i), None, dict(result=((i + 1) % 8) ^ 2)) for i in range(8)]
    for compiler in (BASE, PROBE):
        trace(ROOT, [compiler, legacy], vectors)
    for fmt in (*FORMATS, "signature", "ir"):
        equal(run(ROOT, BASE, legacy, "--emit", fmt), run(ROOT, PROBE, legacy, "--emit", fmt), fmt)
    return len(vectors)


def interface():
    result = {}
    for w in (1, 3, 65, 129):
        cmd = [PROBE, HERE / "typed/Boundary.xdl", "-P", f"W={w}"]
        sig = json.loads(run(ROOT, *cmd, "--emit", "signature"))
        equal(sig["parameters"]["W"], w, "specialization")
        for side, pin, path in (("inputs", "a_data", "a.data"), ("outputs", "b_data", "b.data")):
            equal(sig[side][pin]["type"], f"sint[{w}]", pin)
            equal(sig["interface_pins"][pin]["path"], path, pin)
        report = json.loads(run(ROOT, *cmd, "--emit", "timing"))
        io, = report["io_budgets"]
        equal((io["port"], io["width"], io["edge"], io["min_ns"], io["max_ns"]),
              ("prior", w, "rising", "-3/10", "8/5"), io)
        equal(report["clocks"][0]["period_ns"], "10", report)
        equal(report["sta"], "not_run", "timing")
        def outputs(x, en):
            return dict(a_ready=en, prior=x, b_data=x, bits_out=x, negative=x >> (w-1))

        highest = (1 << w) - 1
        rows = []
        last = 0
        for rst, value, ready in ((1, 0, 0), (0, 0, 1), (0, highest, 0),
                                  (0, 1 << (w-1), 1), (0, highest >> 1, 1), (1, 0, 1)):
            before = outputs(last, ready) if rows else None
            last = highest if rst else value if ready else last
            rows.append((dict(rst=rst, a_data=value, b_ready=ready), before, outputs(last, ready)))
        trace(ROOT, cmd, rows)
        result[w] = dict(edges=len(rows), width=io["width"], min_ns=io["min_ns"], max_ns=io["max_ns"])
    return result


def memory():
    # X originates in a real untouched RAM word. Enumerate every completion
    # of each input and only allow the interpreter to be more conservative.
    inputs, expected, prior = [], [], range(8)
    def push(clk, rst, store, value, holes, limit, candidates):
        nonlocal prior
        inputs.append(dict(clk=clk, rst=rst, store=store, payload=value, holes=holes, limit=limit))
        if clk:
            prior = [4] if rst else candidates
        expected.append(dict(observed=candidates, pending=prior,
                             shifted=[(signed(x, 3) >> 1) % 8 for x in candidates],
                             bigger=[int(signed(x, 3) > signed(limit, 3)) for x in candidates],
                             less_equal=[int(signed(x, 3) <= signed(limit, 3)) for x in candidates]))
    for value, holes, limit in product(range(8), repeat=3):
        if not holes & value:
            push(0, 0, 0, value, holes, limit, sorted({value | (i & holes) for i in range(8)}))
    for value in range(8):
        push(1, 1, 0, 0, 0, 0, [0])
        push(0, 0, 1, value, 0, 0, [value])
        push(1, 0, 1, value, 0, 0, [value])
        push(0, 0, 0, 0, 7, 0, [value])
    raw = "".join(json.dumps(dict(inputs=i)) + "\n" for i in inputs)
    cmd = [PROBE, HERE / "typed/Memory.xdl", "--events", "-", "--known-bits"]
    rows = [json.loads(line) for line in run(ROOT, *cmd, stdin=raw).splitlines()]
    equal(rows.pop(), dict(status="ok", checked=0, events=len(inputs), engine="interpreter"), cmd)
    misses = Counter()
    for i, (row, oracle) in enumerate(zip(rows, expected, strict=True)):
        equal(row["event"], i+1, cmd)
        for name, vals in oracle.items():
            pin = row["after"][name]
            width = 1 if name in {"bigger", "less_equal"} else 3
            for k in range(width):
                bit = 1 << k
                exact = {v & bit for v in vals}
                if pin["known"] & bit:
                    equal(exact, {pin["value"] & bit}, (name, i, k))
                elif len(exact) == 1:
                    if name not in {"bigger", "less_equal"} or len(vals) == 1:
                        raise ValueError((name, i, k, pin, vals))
                    misses[name] += 1
    return dict(events=len(rows), ternary_inputs=3**3 * 8, roundtrips=8, lost=dict(misses))


def mac_faults(work):
    report = {}
    for key, params in MAC.items():
        rows = list(cases(key))
        raw = "".join(json.dumps(dict(inputs=values)) + "\n" for values, _, _ in rows)
        for arm in ARMS:
            cmd = cli(arm, "Trial", dict(zip("WSL", params)))
            source = cmd[1].read_text()
            old, new = (("wide.sign_ext", "wide.zero_ext") if arm == "library" else
                        ("bit_at(product, 2 * W - 1)", "bit_at(product, 2 * W - 1) & 0"))
            # Extending the *product* wrongly changes only bits above the
            # retained slice. Extending one operand wrongly changes the value.
            zero = "cat(bit_at(xa, W - 1) & 0, xa)"
            wrong = f"slice(smul({zero}, xb), 2 * W - 1, 0)"
            if arm == "typed":
                wrong = f"as_sint(slice(smul(as_sint({zero}), xb), 2 * W - 1, 0))"
            for fault, a, b in (("high_only", old, new), ("zero", "smul(xa, xb)", wrong),
                                ("late", "cat(vi,", "cat(old_vi,")):
                equal(source.count(a), 1, (arm, fault))
                cmd[1] = work / "Trial.xdl"
                changed = source.replace(a, b)
                if fault == "late":
                    changed = changed.replace("reg stages:", "reg old_vi: bit = 0\n        reg stages:")
                    changed = changed.replace("next stages =", "next old_vi = en ? vi : old_vi\n        next stages =")
                cmd[1].write_text(changed)
                lines = run(work, *cmd, "--sim", "-", stdin=raw).splitlines()
                equal(len(lines), len(rows) + 1, arm)
                for i, ((inputs, _, good), line) in enumerate(zip(rows, lines[:-1], strict=True), 1):
                    got = json.loads(line)["after"]
                    if good != got:
                        equal(fault == "high_only", False, "masked high bits became visible")
                        pin = "dout" if fault == "zero" else "vo"
                        equal({k for k in got if got[k] != good[k]}, {pin}, fault)
                        report[f"{key}/{arm}/{fault}"] = dict(sample=i, pin=pin, expected=good[pin],
                                                               actual=got[pin], inputs=inputs)
                        break
                else:
                    if fault != "high_only":
                        raise ValueError(f"{arm}/{key}/{fault} was not detected")
                    equal(params[1]+params[0]+2 <= 2*params[0], True, "truncation")
                    report[f"{key}/{arm}/{fault}"] = dict(masked=True, samples=len(rows))
    return report


def edits(work):
    names = ["Control.xdl", "multiply.xdl"]
    original = {name: (HERE / "typed" / name).read_text() for name in names}
    for name, source in original.items():
        (work / name).write_text(source)
    req = dict(version=1, top=names[0], libs=names[1:],
               emit=["ir", "signature", "map", "netmap", *FORMATS])
    out = {}
    with Popen([PROBE, "--session-v1"], stdin=PIPE, stdout=PIPE, text=True, cwd=work) as session:
        def request():
            line = json.dumps(req) + "\n"
            session.stdin.write(line)
            session.stdin.flush()
            hot = json.loads(session.stdout.readline())
            cold = json.loads(run(work, PROBE, "--session-v1", stdin=line, status=int(not hot["ok"])))
            key = "artifacts" if cold["ok"] else "diagnostic"
            equal(hot[key], cold[key], "clean vs hot")
            return hot

        good = request()["artifacts"]
        for label, which, old, new, code, token in [
            ("positive", 0, "value == -1", "value == 4", "E_RANGE", "4"),
            ("negative", 0, "value == -1", "value == -5", "E_RANGE", "-5"),
            ("negative_width", 0, "limit: sint[W]", "limit: sint[-1]", "E_CONST", "-1"),
            ("negative_parameter", 0, "W: pos = 3", "W: pos = -3", "E_CONST", "-3"),
            ("narrow", 0, "sum: sint[W + 1]", "sum: sint[W]", "E_TYPE", "+&"),
            ("shift", 0, "sar(value", "shr(value", "E_TYPE", "value"),
            ("comparison", 0, "limit: sint", "limit: uint", "E_TYPE", "<"),
            ("port", 0, "a = value", "a = as_uint(value)", "E_TYPE", "as_uint"),
            ("product", 1, "smul(a, gain)", "smul(a, as_uint(gain))", "E_TYPE", "as_uint"),
            ("unsigned_product", 1, "smul(a, gain)", "umul(a, gain)", "E_TYPE", "a"),
            ("bad_result", 1, "result: sint", "result: uint", "E_TYPE", "smul"),
            ("generated_limit", 0, "limit: sint[W]", "limit: sint[1048577]", "E_LIMIT", "1048577"),
        ]:
            file = names[which]
            equal(original[file].count(old), 1, old)
            changed = original[file].replace(old, new)
            (work / file).write_text(changed)
            diag = request()["diagnostic"]
            pos = diag["primary"]
            equal((diag["code"], pos["file"]), (code, file), label)
            line = changed.splitlines()[pos["line"]-1]
            equal(line[pos["column"]-1:pos["end_column"]-1], token, label)
            out[label] = dict(code=code, at=pos, token=token, message=diag["message"])
            (work / file).write_text(original[file])
            equal(request()["artifacts"], good, f"recovery {label}")
        for w in 1, 65, 129, 3:
            req["params"] = dict(W=w)
            rebuilt = request()["artifacts"]
            equal(rebuilt["signature"]["outputs"]["sum"]["type"], f"sint[{w+1}]", w)
            if w == 3:
                equal(rebuilt, good, "restored specialization")
        session.stdin.close()
        equal(session.wait(timeout=10), 1, "expected prior diagnostic")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        out = dict(names=names(), interface=interface(), memory=memory(),
                   mac_faults=mac_faults(Path(tmp)), edits=edits(Path(tmp)))
    save(out, "faults.json", args.record)
