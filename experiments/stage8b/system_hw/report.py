"""Recompute the archived stimuli and coverage without invoking HDL tools."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...interconnect.measure import cold
from ...stage7d.measure import digest
from ...stage8a.system_netlist import TARGETS
from ..mcu import PROFILES, SIZE
from ..system import prepare
from ..system.audit import check
from .structure import DEPTH, WIDTH

CASES = [f"{stage}/{profile}" for stage, profiles in PROFILES.items() for profile in profiles]


def stimulus(work, case):
    check(case, case.rows)
    return dict(samples=case.samples, scan=DEPTH, vectors_sha256=digest(work/"vectors.jsonl"),
                final_sha256=sha256(case.reference.final).hexdigest())


def emit(work, compiler, case, target):
    command = ["/usr/bin/env", "PATH=", compiler, *case.args, "--emit", target]
    return cold(work, command)


def validate(case, target, result):
    raw, mapped = result["raw"], result["mapped"]
    if raw["definitions"] != len(case.graph) or raw["children"] != case.record["children"] + 3:
        raise ValueError("different project size")
    if case.stage == "r6a2" and raw["interrupts"]["endpoint"] != "Mcu.soc.core.cpu.csr":
        raise ValueError("missing interrupt path")
    for name, image, writes in (("boot", case.reference.rom, 0), ("scratch", case.reference.ram, 1)):
        shape = dict(depth=DEPTH, width=WIDTH, reads=1, writes=writes)
        if target == "gates":
            shape = dict(data_flops=SIZE*8) if writes else dict(constant_words=DEPTH)
        if raw[name] != dict(shape, initial_sha256=sha256(image).hexdigest()):
            raise ValueError(f"{name}: storage or image drift")
    if not SIZE*8 <= mapped["flops"] < mapped["cells"]:
        raise ValueError("implausible netlist size")
    if result["bytes"] <= 0 or len(bytes.fromhex(result["sha256"])) != 32:
        raise ValueError("missing artifact fingerprint")


def review(path, compiler=None):
    report = json.loads(path.read_text())
    if set(report["projects"]) != set(CASES) or set(report["inputs"]) != set(CASES):
        raise ValueError("expected all ten profiles")
    if len(bytes.fromhex(report["tools"]["compiler_sha256"])) != 32:
        raise ValueError("missing compiler fingerprint")
    samples = 0
    for name, results in report["projects"].items():
        if set(results) != set(TARGETS):
            raise ValueError(f"{name}: expected all four targets")
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            case = prepare(work, *name.split("/"))
            if report["inputs"][name] != stimulus(work, case):
                raise ValueError(f"{name}: incomplete or different stimulus")
            for target, result in results.items():
                try:
                    validate(case, target, result)
                    if compiler is not None:
                        _, emitted = emit(work, compiler, case, target)
                        if any(result[k] != emitted[k] for k in ("sha256", "bytes")):
                            raise ValueError("different exported artifact")
                except ValueError as exc:
                    raise ValueError(f"{name} {target}: {exc}") from exc
        samples += case.samples
    exports = len(CASES) * len(TARGETS)
    factor = 2 * len(TARGETS)
    return dict(exports=exports, replays=exports*2, firmware_cycles=samples*factor,
                scan_cycles=len(CASES)*DEPTH*factor)
