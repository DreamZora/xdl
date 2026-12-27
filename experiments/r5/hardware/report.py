"""Reconstruct each bus-specific stimulus and check the full R5 hardware matrix."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage7d.measure import digest
from ...stage8b.system_hw.report import emit, stimulus, validate
from . import BASELINE, BUSES, PROFILES, SIZE, TARGETS, prepare

CASES = [f"{bus}/{profile}" for bus in BUSES for profile in PROFILES]
ARCHIVE = Path(__file__).with_name("results.json")


def inputs(work, bus, case):
    if bus == "axi":
        result = stimulus(work, case)
    else:
        from ..system import audit
        audit(case, case.rows)
        if len(case.rows) != case.samples + SIZE // 4:
            raise ValueError("incomplete AHB memory scan")
        result = dict(samples=case.samples, scan=SIZE // 4,
                      vectors_sha256=digest(work / "vectors.jsonl"),
                      final_sha256=sha256(case.reference.final).hexdigest())
    # Retain every completed PENDING read. The bypass variant takes a
    # different branch and cannot be treated as a latency-only change.
    before = [pins for _, _, pins in case.rows[1:case.samples]]
    pending = [pins["prdata"] for pins in before
               if pins["psel"] and pins["penable"] and pins["pready"]
               and not pins["pwrite"] and pins["paddr"] == 0x1074]
    if pending != ([2, 2, 3, 0] if bus == "fast" else [2, 3, 0]):
        raise ValueError(f"{bus} {case.profile}: unexpected PENDING reads {pending}")
    return dict(result, pending=pending, retired=sum(row["retire"] for row in before))


def costs(record):
    """Classify every mapped cell and exclude scope annotations from totals."""
    metrics, mapped = record["logic"], record["mapped"]
    kinds = metrics["kinds"]
    if any(type(n) is not int or n <= 0 for n in kinds.values()):
        raise ValueError("invalid cell count")
    metadata = kinds.get("$scopeinfo", 0)
    if metadata != metrics["metadata"] or sum(kinds.values()) != metadata + mapped["cells"]:
        raise ValueError("unaccounted cells or scope metadata")
    if any(k != "$scopeinfo" and (not k.startswith("$_") or "LATCH" in k) for k in kinds):
        raise ValueError("unexpected mapped primitive")
    flops = sum(n for k, n in kinds.items() if "DFF" in k)
    if flops != mapped["flops"] or metrics["combinational"] + flops != mapped["cells"]:
        raise ValueError("different register or logic count")
    if not 0 < metrics["depth"] <= metrics["combinational"]:
        raise ValueError("invalid combinational depth")
    path = metrics["path"]
    if not path["start"] or not path["end"] or sum(path["gates"].values()) != metrics["depth"]:
        raise ValueError("missing endpoints or depth mismatch")
    if any(k == "$scopeinfo" or "DFF" in k or not 0 < n <= kinds.get(k, 0)
           for k, n in path["gates"].items()):
        raise ValueError("unexpected cell on path")


def check_response(bus, actual):
    expected = dict(buffered=1, value=32) if bus == "ahb" else dict(buffered=0, value=0)
    if actual != expected:
        raise ValueError(f"{bus}: expected {expected} response flops, got {actual}")


def check_record(bus, case, target, stimulus_record, record):
    validate(case, target, record)
    costs(record)
    baseline = json.loads(BASELINE.read_text())
    name = f"r6a2/{case.profile}"
    original = baseline["projects"][name][target]
    if bus == "axi":
        current = {k: v for k, v in record.items() if k != "logic"}
        original_inputs = baseline["inputs"][name]
        if any(stimulus_record[k] != v for k, v in original_inputs.items()) or current != original:
            raise ValueError(f"{name} {target}: different AXI stimulus, export or synthesis")
    else:
        check_response(bus, record["logic"].get("response"))
        for key in ("boot", "scratch", "interrupts"):
            if original["raw"][key] != record["raw"][key]:
                raise ValueError(f"{name} {target}: different {key} than AXI")
        if stimulus_record["final_sha256"] != baseline["inputs"][name]["final_sha256"]:
            raise ValueError(f"{name} {target}: different final RAM than AXI")


def check_return_delta(projects):
    """Count all flops too, in case synthesis hid a retained word under a new alias."""
    for profile in PROFILES:
        registered = projects.get(f"ahb/{profile}", {})
        direct = projects.get(f"fast/{profile}", {})
        for target in registered.keys() & direct.keys():
            before = registered[target]["mapped"]["flops"]
            after = direct[target]["mapped"]["flops"]
            if before - after != 33:
                raise ValueError(f"{profile} {target}: expected 33 fewer response flops, got {before-after}")


def review(report, compiler=None):
    projects = report["projects"]
    if set(projects) != set(CASES) or set(report["inputs"]) != set(CASES):
        raise ValueError("expected three configurations and both firmware profiles")
    if len(bytes.fromhex(report["tools"]["compiler_sha256"])) != 32:
        raise ValueError("missing compiler fingerprint")
    counts = dict.fromkeys(BUSES, 0)
    for name, results in projects.items():
        if set(results) != set(TARGETS):
            raise ValueError(f"{name}: expected four hardware targets")
        bus, profile = name.split("/")
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            case = prepare(work, bus, profile)
            observed = inputs(work, bus, case)
            if observed != report["inputs"][name]:
                raise ValueError(f"{name}: changed vectors, samples or final RAM")
            for target, result in results.items():
                check_record(bus, case, target, observed, result)
                if compiler:
                    _, output = emit(work, compiler, case, target)
                    if any(result[k] != output[k] for k in ("sha256", "bytes")):
                        raise ValueError(f"{name} {target}: changed export")
            counts[bus] += case.samples
    check_return_delta(projects)
    exports = len(projects) * len(TARGETS)
    return dict(exports=exports, replays=2*exports, samples=counts,
                firmware_cycles=2*len(TARGETS)*sum(counts.values()),
                scan_cycles=2*exports*(SIZE//4))
