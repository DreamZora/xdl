"""Rebuild both return paths and replay the original two-clock system, isolated."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, require
from experiments.stage141events.__main__ import sandbox
from experiments.stage167 import check, oracle
from . import probe, variants


def check_pin_order(work, box):
    # Named Xumi bindings would miss an accidental change for positional RTL users.
    for fmt in ("v", "sv"):
        def pins(module, *args):
            rtl = call(work, *box, *args, "--emit", fmt, "--no-source-comments")
            return rtl.split("module " + module + "(", 1)[1].split(");", 1)[0].split()

        old = pins("mailbox", "lib/io/mailbox.xum", "-P", "W=33")
        require(old == pins("reply_path", *variants.REPLY), (fmt, "changed reply interface"))


def exercise(work, compiler, engine, variant, synth):
    _, *args = variants.prepare(work, compiler, variant)
    box = sandbox(compiler, work)
    cmd = [*box, *args]
    check_pin_order(work, box)
    resource = json.loads(call(work, *box, "resources", *variants.REPLY))
    bits = resource["estimate"]["state_bits"]
    require(bits == 107, resource["estimate"])
    result = dict(path=probe.exercise(work, box, engine, synth), state_bits=bits, clocks=[])
    original = json.loads((check.HERE / "results.json").read_text())
    for (host, device), former in zip(check.CLOCKS, original["runs"], strict=True):
        rows = oracle.suite(host, device)
        actual = check.simulate(work, cmd, engine, host, device, rows)
        # Compare every acceptance, execution, response and reset disposition.
        require(actual == oracle.audit(rows, host, device), (variant, host, device))
        require(actual["tickets"] == former["tickets"], "frozen transaction timing changed")
        # The single-outstanding fabric never needs both slots. A system-only
        # acceptance trial would therefore fail to expose this wrong cut.
        bypass = ["bypass.xum" if a == "reply_path.xum" else a for a in args]
        require(actual == check.simulate(work, [*box, *bypass], engine, host, device, rows),
                "bypass unexpectedly changed single-outstanding traffic")
        result["clocks"].append(actual | {"tickets": len(actual["tickets"])})
        if synth:
            cost = check.hardware(work, cmd, rows)
            require(result.setdefault("hardware", cost) == cost, "different hardware")
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    cli.add_argument("--jit", type=Path)
    cli.add_argument("--simulation-only", action="store_true")
    args = cli.parse_args()
    report = dict(engines=[], variants=["hand", "generated"])
    for engine, compiler in (("interpreter", args.compiler), ("orc", args.jit)):
        if compiler is None:
            continue
        report["engines"].append(engine)
        synth = engine == "interpreter" and not args.simulation_only
        for variant in report["variants"]:
            with TemporaryDirectory() as tmp:
                test = exercise(Path(tmp), compiler.resolve(strict=True), engine, variant, synth)
            if synth:
                costs = dict(fabric=test.pop("hardware"), path=test["path"].pop("hardware"))
                require(report.setdefault("hardware", costs) == costs, "explicit/chain costs differ")
            require(report.setdefault("behavior", test) == test, (engine, variant, "behavior differs"))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
