"""Recompute the fixed inputs, scan coverage and structural evidence offline."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from ...r5.hardware.report import costs
from ...r6b.hardware.report import delta
from ...stage7d.measure import digest
from ...stage8b.system_hw.report import emit
from .. import arbiter, cpu, firmware as fw
from . import CORES, NAMES, PROFILES, TARGETS, TOP
from .structure import size

ARCHIVE = Path(__file__).with_name("results.json")
DEPTH = fw.SIZE // 4


def scan(case, profile):
    if len(case.rows) != case.samples + DEPTH or any(r[0]["scan"] for r in case.rows[:case.samples]):
        raise ValueError("missing or premature scan")
    rom, ram = bytearray(), bytearray()
    for index, (pins, after, before) in enumerate(case.rows[case.samples:]):
        if (pins["rst"], pins["scan"], pins["scan_addr"]) != (1, 1, index):
            raise ValueError(f"wrong scan address or reset at {index}")
        for key, block in (("probe_rom", rom), ("probe_ram", ram)):
            if after[key] != before[key]:
                raise ValueError(f"scan drift on {key} at {index}")
            block.extend(after[key].to_bytes(4, "little"))
    if rom != fw.image(profile):
        raise ValueError("changed boot ROM")
    expected = bytearray(fw.data())
    src, dst = fw.SRC - fw.DATA, fw.DST - fw.DATA
    expected[dst:dst+fw.LENGTH] = expected[src:src+fw.LENGTH]
    scratch = int.from_bytes(ram[-8:-4], "little")
    if (profile == "race") != bool(scratch) or scratch > case.samples:
        raise ValueError("unexpected scratch count")
    errors = int(profile == "retry")
    expected[-16:] = b"".join(n.to_bytes(4, "little") for n in (errors+1, errors, scratch, 1))
    if expected != ram:
        offset = next(i for i in range(fw.SIZE) if expected[i] != ram[i])
        raise ValueError(f"wrong final RAM at {fw.DATA+offset:#x}")
    return dict(rom_sha256=sha256(rom).hexdigest(), scratch=scratch, ram_sha256=sha256(ram).hexdigest())


def inputs(work, case, core, profile):
    if case.ports.name != TOP or not case.rows[0][0]["rst"] or case.samples <= 1:
        raise ValueError("wrong top, missing initial reset or empty execution")
    checked = scan(case, profile)
    body = case.rows[:case.samples]
    final = b"".join(after["probe_ram"].to_bytes(4, "little")
                     for _, after, _ in case.rows[case.samples:])
    transfers = arbiter.audit(body, profile, final)
    program = cpu.audit(body, profile)
    if (checked["scratch"] != transfers["scratch"] or checked["scratch"] != program["scratch"]
            or bool(program["overlap"]) != (core == "pipe")):
        raise ValueError("inconsistent scratch count or core type")
    return dict(samples=case.samples, scan=DEPTH, outputs=len(case.ports.outputs),
                output_bits=sum(case.ports.outputs.values()),
                vectors_sha256=digest(work/"vectors.jsonl"), cpu=program,
                collisions=transfers["collisions"], commands=transfers["commands"], **checked)


def shape(graph, profile, target):
    result = size(graph)
    for unit, image, writes in (("boot", fw.image(profile), 0), ("shared", fw.data(), 1)):
        if target == "gates":
            params = dict(data_flops=fw.SIZE*8) if writes else dict(constant_words=DEPTH)
        else:
            params = dict(depth=DEPTH, width=32, reads=1, writes=writes)
        result[unit] = dict(**params, initial_sha256=sha256(image).hexdigest())
    return result


def check_record(graph, profile, target, record):
    if record["raw"] != shape(graph, profile, target):
        raise ValueError("changed hierarchy, port count or image")
    if record["bytes"] <= 0 or len(bytes.fromhex(record["sha256"])) != 32:
        raise ValueError("missing artifact fingerprint")
    if record["mapped"]["flops"] < fw.SIZE * 8:
        raise ValueError("lost shared RAM")
    costs(record)


def differences(projects):
    result = {}
    for profile in PROFILES:
        old, pipe = (projects.get(f"{core}/{profile}") for core in CORES)
        if old is None or pipe is None:
            continue
        if set(old) != set(pipe):
            raise ValueError("different targets across cores")
        result[profile] = {}
        for target, baseline in old.items():
            candidate = pipe[target]
            if baseline["sha256"] == candidate["sha256"] or baseline["raw"] != candidate["raw"]:
                raise ValueError("stale core or changed memory structure")
            result[profile][target] = delta(baseline, candidate)
    return result


def review(report, compiler=None):
    from ..system import DEFAULT, prepare
    if set(report["projects"]) != set(NAMES) or set(report["inputs"]) != set(NAMES):
        raise ValueError("need both cores and all three profiles")
    tools = report["tools"]
    if (len(bytes.fromhex(tools["compiler_sha256"])) != 32
            or compiler and digest(compiler) != tools["compiler_sha256"]):
        raise ValueError("missing or mismatched compiler")
    counts = dict.fromkeys(CORES, 0)
    for name, results in report["projects"].items():
        core, profile = name.split("/")
        if set(results) != set(TARGETS):
            raise ValueError(f"{name}: incomplete hardware paths")
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            case = prepare(work, core, profile, compiler=compiler or DEFAULT)
            if report["inputs"][name] != inputs(work, case, core, profile):
                raise ValueError(f"{name}: changed stimulus or final scan")
            for t, record in results.items():
                check_record(case.graph, profile, t, record)
                if compiler:
                    _, exported = emit(work, compiler, case, t)
                    if any(record[k] != exported[k] for k in ("sha256", "bytes")):
                        raise ValueError(f"{name} {t}: changed export")
            counts[core] += case.samples
    if report["delta"] != differences(report["projects"]):
        raise ValueError("mismatched cross-core resource delta")
    runs = len(NAMES) * len(TARGETS) * 2
    return dict(samples=counts, exports=runs//2, replays=runs, scan_cycles=runs*DEPTH,
                program_cycles=sum(counts.values())*len(TARGETS)*2)
