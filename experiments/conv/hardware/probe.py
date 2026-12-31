"""Separate FSM recoding from extra physical read-address flops in Conv."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage7a.runner import invoke, success
from ...syntax.verify_rtl import run, yosys_read
from ..project import materialize


def counts(module):
    pins = [bit for cell in module["cells"].values() if "DFF" in cell["type"]
            for bit in cell["connections"]["Q"]]
    q = set(pins)
    if not q or len(q) != len(pins) or any(type(b) is not int for b in q):
        raise ValueError("missing or aliased register Q")
    nets = module["netnames"]
    phase = q.intersection(nets["core.ctrl.phase"]["bits"])
    slot = q.intersection(nets["queue.front"]["bits"])
    slots = {name: len(q.intersection(net["bits"])) for name, net in nets.items()
             if "queue." in name and "$rdreg[" in name and name.endswith("$q")}
    copies = {bit for name in slots for bit in nets[name]["bits"] if bit in q}
    if len(slot) != 1 or not phase or (slot & copies) or (phase & (slot | copies)):
        raise ValueError("missing or aliased controller and queue state")
    return dict(flops=len(q), phase=len(phase), front=len(slot), read_registers=slots,
                other=len(q - phase - slot - copies))


def probe(work, command, target):
    rtl = target in ("sv", "v")
    source = success(invoke(work, command, "--emit", target)).encode()
    (work / (f"input.{target}" if rtl else "input.il")).write_bytes(source)
    read = yosys_read(target, "input") if rtl else "read_rtlil input.il"
    report = dict(sha256=sha256(source).hexdigest())
    for name, options in (("default", ""), ("nofsm", "-nofsm")):
        run(work, "yosys", "-q", "-p",
            f"{read}; hierarchy -check -top Conv; synth -top Conv -flatten -noabc {options}; "
            "check -assert; write_json state.json", timeout=600)
        report[name] = counts(json.loads((work/"state.json").read_bytes())["modules"]["Conv"])
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        command = materialize(work, args.compiler)
        result = {name: probe(work, command, name) for name in ("sv", "v", "rtlil", "gates")}
        print(json.dumps(result, sort_keys=True, indent=2))
