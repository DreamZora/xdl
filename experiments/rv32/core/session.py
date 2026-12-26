"""Replace firmware on one V1 simulation path without touching the hardware."""

from contextlib import contextmanager
from types import SimpleNamespace

from ...stage6a.oracle import vectors_text
from ...stage7d.check_session import request
from ...stage7d.edits import finish, launch
from ...stage7d.long_session import EMIT, encode
from .oracle import GRAPH, cases, vectors

ORDER = ("sum", "edges", "sum_wait", "edges_wait")
REPLACEMENTS = 100


@contextmanager
def session(work, binary):
    with launch(work, [binary, "--session-v1"]) as process:
        try:
            yield process
            finish(process, 0)
        finally:
            if process.poll() is None:
                process.kill()


def program(case, engine):
    rows, _ = vectors(case, {})
    trace = [dict(sample=i, before=before or None, after=after)
             for i, (_, after, before) in enumerate(rows, 1)]
    trace.append(dict(engine=engine, status="ok", samples=len(rows), checked=len(rows)))
    return vectors_text(SimpleNamespace(vectors=rows)), encode(trace), len(rows)


def verify(reply, expected, reused):
    if reply["ok"] is not True:
        raise ValueError(f"V1 failed: {reply.get('diagnostic')}")
    active = sorted(GRAPH)
    cold = not reused
    if (reply["plan_reused"] is not reused or reply["timing_rebound"] is not cold
            or sorted(reply["rebuilt"]) != (active if cold else [])
            or sorted(reply["reused"]) != (active if reused else [])):
        raise ValueError(f"wrong plan, timing or module reuse, expected reuse={reused}")
    if (reply["top"] != "Core32" or "diagnostic" in reply or "bundle" in reply
            or set(reply["artifacts"]) != set(EMIT)
            or set(reply["artifacts"]["ir"]["definitions"]) != set(GRAPH)
            or encode(reply["trace"]) != expected):
        raise ValueError("wrong V1 artifacts, engine or reset-to-exit trace")
    return encode(reply["artifacts"])


def check(work, command, engine):
    binary, top, *options = command
    libs = [value for option, value in zip(options, options[1:]) if option == "--lib"]
    message = dict(version=1, engine=engine, top=top, libs=libs, params={},
                   emit=EMIT, sim="program.jsonl")
    programs = {c.name: program(c, engine) for c in cases() if c.name in ORDER}
    initial = None
    samples = 0
    with session(work, binary) as warm:
        for step in range(REPLACEMENTS + 1):
            name = ORDER[step % len(ORDER)]
            stimulus, expected, count = programs[name]
            (work / message["sim"]).write_text(stimulus)
            try:
                hot = verify(request(warm, message), expected, step > 0)
                with session(work, binary) as cold:
                    fresh = verify(request(cold, message), expected, False)
                if step == 0:
                    initial = fresh
                if hot != fresh or hot != initial:
                    raise ValueError("hardware artifacts changed when replacing firmware")
            except (ValueError, KeyError) as error:
                raise ValueError(f"{engine} replacement {step} {name}: {error}") from error
            samples += count
    return dict(requests=REPLACEMENTS + 1, replacements=REPLACEMENTS, reused=REPLACEMENTS,
                samples=samples, order=list(ORDER), artifacts=EMIT)
