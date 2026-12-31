"""Exercise every variant in isolation and compare against independent transactions."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xumi_tools.observe import Stream, points

from ..baselines.runner import check_fault
from ..rtl_map.audit import require
from ..stage6a.oracle import _check, _samples, vectors_text
from ..stage6b import runner as events
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest
from ..stage13.cases import event_case
from .hardware import FORMATS, replay
from .project import audit, graph, prepare


def watch(case, trace):
    """Run the optional verification library on observed pins, outside the circuit."""
    fields = ["data_out"]
    if case.name == "GrantPair":
        fields.append("source_b")
    stream = Stream("valid_out", "ready_out", fields)
    actual = []
    for (pins, _, _), line in zip(case.vectors, trace, strict=True):
        result = json.loads(line)
        actual.append((pins, result["after"], result["before"]))
    for point in points(actual, case.vectors, reset="rst"):
        stream.step(point)
    require(stream.delivered and stream.stalls and stream.cancelled_holds,
            f"{case.key} missing stalls, deliveries or cancellations")
    return dict(stalls=stream.stalls, delivered=stream.delivered, cancelled_holds=stream.cancelled_holds)


def simulate(work, cmd, case, engine, fault):
    explicit = case.name == "LevelMonitor"
    mode = "--events" if explicit else "--sim"
    result = invoke(work, cmd, mode, "vectors.jsonl", "--engine", engine, "--batch-size", "7")
    if engine == "orc" and case.name in ("LevelMonitor", "StoredFifo"):
        detail = "explicit clock events" if explicit else "memory cells"
        require(result.returncode == 1 and not result.stdout and "E_TARGET:" in result.stderr
                and detail in result.stderr, f"expected refusal of {detail}, got {result.stderr}")
        return dict(status="E_TARGET", reason=detail)
    if fault:
        if not explicit:
            check_fault(result, cmd, case, fault)
        else:
            n, _, pin, want, got = fault
            message = f"E_MISMATCH: event {n} signal={pin} expected={want} actual={got} inputs="
            lines = result.stdout.splitlines()
            require(result.returncode == 1 and len(lines) == n-1 and message in result.stderr,
                    f"expected {message}, got {result.stderr}")
            pins, _ = json.JSONDecoder().raw_decode(result.stderr.split(message, 1)[1])
            require(pins == case.vectors[n-1][0], "wrong event stimulus")
            for index, line in enumerate(lines, 1):
                _check(line, dict(event=index, after=case.vectors[index-1][1]), f"event {index}")
        return dict(status="detected")

    stats = dict(status="passed")
    if explicit:
        events.verify_sim(event_case(case), result, True, False)
        return stats
    lines = success(result).splitlines()
    n = len(case.vectors)
    require(len(lines) == n + 1, f"incomplete replay {case.key}")
    _samples(case, lines[:-1])
    _check(lines[-1], dict(engine=engine, status="ok", samples=n, checked=n), "completion")
    if case.domains:
        stats["monitor"] = watch(case, lines[:-1])
    return stats


def trial(binary, orc, quick, case, variant, *, rc1=False):
    with TemporaryDirectory(prefix="xumi-std-") as tmp:
        work = Path(tmp)
        cmd, sources, fault = prepare(work, binary, case, variant, rc1=rc1)
        result = audit(work, cmd, case, variant, sources)
        vectors = (events.vectors(event_case(case), True) if case.name == "LevelMonitor"
                   else vectors_text(case))
        (work / "vectors.jsonl").write_text(vectors)
        # Only the explicit two-word implementation carries a separate head bit.
        bits = case.state_bits + int(variant == "explicit" and case.name == "GrantPair")
        result.update(variant=variant, samples=len(case.vectors), first_difference=fault,
                      source_bits=bits, sources=sources, vectors=digest(work / "vectors.jsonl"),
                      hardware={}, engines={})
        for engine, executable in (("interpreter", binary), ("orc", orc)):
            stats = (simulate(work, [executable, *cmd[1:]], case, engine, fault)
                     if executable else dict(status="not_run"))
            result["engines"][engine] = stats
        if not quick:
            for target in FORMATS:
                text = success(invoke(work, cmd, "--emit", target))
                require(sha256(text.encode()).hexdigest() == result["outputs"][target]["sha256"],
                        f"stale output {target}")
                cost = replay(work, case, graph(case, variant), target, text, fault, bits)
                result["hardware"][target] = cost
        return result
