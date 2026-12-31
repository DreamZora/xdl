"""Check CLI failures, all defined samples, incremental builds, and actual hardware."""

from difflib import SequenceMatcher
import json
from pathlib import Path
import re
from subprocess import run
from tempfile import TemporaryDirectory

from experiments.stage39c import require
from .fixtures import EDIT, MEASURE, fragment
from .hardware import FORMATS, hardware

HERE = Path(__file__).resolve().parent
ARMS = ("explicit", "direct")


def params(case, arm):
    return case.params | case.explicit if arm == "explicit" else case.params


def command(compiler, source, settings):
    args = [compiler, source]
    for name, value in settings.items():
        args.extend(("-P", f"{name}={value}"))
    return args


def trace(case):
    result = [dict(sample=i, before=row.get("before"), after=row["expect"])
              for i, row in enumerate(case.rows, 1)]
    result.append(dict(checked=len(case.rows), engine="interpreter", samples=len(case.rows),
                       status="ok"))
    return result


def check_structure(case, graph, settings):
    require(graph["module"] == case.top and graph["parameters"] == settings, "wrong parameters")
    signals = graph["signals"]
    for role, reference in [("input", dict(clk=1) | case.inputs), ("output", case.outputs),
                            ("register", case.registers)]:
        widths = {k: v["width"] for k, v in signals.items() if v["role"] == role}
        require(widths == reference, f"wrong {role} widths: {widths} != {reference}")
    ports = {key: sig["at"] for key, sig in signals.items() if sig["direction"] is not None}
    order = sorted(ports, key=lambda key: (ports[key]["line"], ports[key]["column"]))
    require(order == ["clk", *case.inputs, *case.outputs], "changed port order")
    require(not any("div" in node["op"] for node in graph["nodes"]), "divider in hardware IR")
    return len(graph["nodes"])


def invoke(work, args, stdin=None):
    return run(args, cwd=work, input=stdin, capture_output=True, text=True, timeout=30)


def successful(work, args, stdin=None):
    result = invoke(work, args, stdin)
    require(not result.returncode and not result.stderr, f"{args}: {result.stderr}")
    return result.stdout


def simulate(work, args, case):
    inputs = "".join(json.dumps(row)+"\n" for row in case.rows)
    data = successful(work, [*args, "--sim", "-"], inputs)
    require([json.loads(line) for line in data.splitlines()] == trace(case), "wrong trace")


def rejection(work, args):
    result = invoke(work, [*args, "--emit", "ir"])
    error = result.stderr.strip()
    require(result.returncode == 1 and not result.stdout and
            re.search(r"\.xum:\d+:\d+: E_\w+:", error) and "(end column " in error,
            f"expected source diagnostic: {args} got {error}")
    if "SPAN=71" in args or "WORD_BITS=31" in args:
        require("exact division" in error, f"incorrect rejection: {error}")
    else:
        require("E_CONSTRAINT" in error, f"incorrect constraint failure: {error}")
    return error


def bad_inputs(cases, arm):
    if cases[0].top == "classify":
        yield from [dict(SPAN=71), dict(LOW=55), dict(HIGH=71)]
    else:
        yield dict(WORD_BITS=31)
    if arm == "explicit":
        for c in cases:
            for name, value in c.explicit.items():
                for wrong in [value-1, value+1]:
                    if wrong > 0:
                        yield params(c, arm) | {name: wrong}


def session(work, compiler, source, settings, cases):
    requests = []
    for c, p in zip(cases, settings, strict=True):
        path = work/(str(len(requests))+".jsonl")
        path.write_text("".join(json.dumps(row)+"\n" for row in c.rows))
        requests.append(dict(version=1, top=source, params=p, emit=["ir", *FORMATS], sim=path.name))

    def execute(batch):
        text = "".join(json.dumps(r)+"\n" for r in batch)
        return [json.loads(line) for line in successful(work, [compiler, "--session-v1"], text).splitlines()]

    clean = []
    for req, c in zip(requests, cases, strict=True):
        (row,) = execute([req])
        require(row.get("trace") == trace(c), f"cold failure {source}: {c.params}")
        clean.append(row)
    sequence = [0, 0, *range(1, len(cases)), 0]
    rows = execute([requests[i] for i in sequence])
    for index, (ref, row) in enumerate(zip(sequence, rows, strict=True)):
        require(row["ok"] and row["artifacts"] == clean[ref]["artifacts"]
                and row["trace"] == clean[ref]["trace"], "incremental difference")
        require(row["rebuilt"] == ([] if index == 1 else [cases[0].top])
                and row["plan_reused"] == (index == 1), "wrong invalidation")


def evaluate(work, compiler, source, arm, cases):
    settings = [params(c, arm) for c in cases]
    errors = [rejection(work, command(compiler, source, p)) for p in bad_inputs(cases, arm)]
    session(work, compiler, source, settings, cases)
    results = []
    generated = []
    for index, (c, p) in enumerate(zip(cases, settings, strict=True)):
        args = command(compiler, source, p if index else {})
        graph = json.loads(successful(work, [*args, "--emit", "ir"]))
        count = check_structure(c, graph, p)
        simulate(work, args, c)
        outputs = {}
        for fmt in FORMATS:
            text, outputs[fmt] = hardware(work, args, c, fmt)
            generated.append(text)
        results.append(dict(parameters=p, cycles=len(c.rows), nodes=count,
                            state=sum(c.registers.values()), formats=outputs))
    return dict(errors=errors, results=results), generated


def faults(work, compiler, source):
    case = MEASURE[0]
    changes = {"low": ("$ceil_div(LOW", "$floor_div(LOW", "inside_band"),
               "high": ("$floor_div(HIGH", "$ceil_div(HIGH", "inside_band"),
               "lane": ("second ?", "!second ?", "value")}
    first = {}
    predicate = {"low": lambda x: x["expect"]["value"] == 1,
                 "high": lambda x: x["expect"]["value"] == 8,
                 "lane": lambda x: x["inputs"]["readings"] == 16}
    for key, (old, new, signal) in changes.items():
        require(source.count(old) == 1, f"mutation site missing: {old}")
        (work/"fault.xum").write_text(source.replace(old, new))
        vectors = "".join(json.dumps(row)+"\n" for row in case.rows)
        out = invoke(work, [compiler, "fault.xum", "--sim", "-"], vectors)
        error = out.stderr.strip()
        index = next(i for i, r in enumerate(case.rows, 1) if predicate[key](r))
        require(out.returncode == 1 and "E_MISMATCH:" in error and
                f"sample {index} phase=after signal={signal} expected=0 actual=1" in error, error)
        first[key] = error
    return first


def measure(compiler):
    with TemporaryDirectory() as root:
        work = Path(root)
        runs, generated = {}, {}
        for arm in ARMS:
            source = arm+".xum"
            text = (HERE/"measured"/source).read_text()
            (work/source).write_text(text)
            runs[arm], generated[arm] = evaluate(work, compiler, source, arm, MEASURE)
        require(generated["direct"] == generated["explicit"], "holdout hardware changed")
        runs["faults"] = faults(work, compiler, (work/"direct.xum").read_text())
        return runs


def template(compiler):
    with TemporaryDirectory() as root:
        work = Path(root)
        source = "fragment.xum"
        (work/source).write_text((HERE/"edit"/source).read_text())
        simulate(work, [compiler, source], EDIT[0])
        # This non-default case has the same port width but different flag positions.
        changed = fragment(32, 20)
        args = command(compiler, source, changed.params)
        rows = "".join(json.dumps(row)+"\n" for row in changed.rows)
        out = invoke(work, [*args, "--sim", "-"], rows)
        require(out.returncode == 1 and "E_MISMATCH" in out.stderr, "unmodified program passes")
        return out.stderr.strip()


def edit_stats(arm, draft):
    start = (HERE/"edit"/"fragment.xum").read_text()
    text = (draft/"fragment.xum").read_text()
    block = "    sync rising(clk)"
    unchanged = text.endswith(start[start.index(block):])
    edits = SequenceMatcher(None, start.splitlines(), text.splitlines()).get_opcodes()
    elapsed = int((draft/"end").read_text()) - int((draft/"start").read_text())
    header = re.sub(r"//[^\n]*", "", text.split(block)[0])
    if arm == "direct":
        method = all(op in header for op in ("$bits", "$ceil_div", "$floor_div", "/"))
    else:
        method = "bits" in header and "exact_div" in header and "/" not in header and "$" not in header
    return dict(unchanged=unchanged, method=method, elapsed_ns=elapsed,
                added=sum(d-c for tag, _, _, c, d in edits if tag != "equal"),
                removed=sum(b-a for tag, a, b, _, _ in edits if tag != "equal"))


def score(compiler):
    results = {}
    generated = {}
    for arm in ARMS:
        folder = HERE/"answers"/arm
        drafts = sorted(d for d in folder.iterdir() if d.is_dir())
        require(0 < len(drafts) <= 3, "missing draft or over budget")
        attempts = results[arm] = []
        elapsed = 0
        for i, draft in enumerate(drafts, 1):
            record = edit_stats(arm, draft)
            attempts.append(record)
            elapsed += record["elapsed_ns"]
            with TemporaryDirectory() as root:
                work = Path(root)
                source = "fragment.xum"
                (work/source).write_bytes((draft/source).read_bytes())
                public = invoke(work, [compiler, source, "--emit", "ir"])
                record.update(public=public.returncode, diagnostic=public.stderr.strip(), passed=False)
                if public.returncode:
                    continue
                require(i == len(drafts), "repair after a successful public compile")
                try:
                    report, generated[arm] = evaluate(work, compiler, source, arm, EDIT)
                    record.update(report)
                    record["passed"] = (record["unchanged"] and record["method"]
                                        and 0 <= elapsed <= 480*10**9)
                except ValueError as exc:
                    record["failure"] = str(exc)
    if len(generated) == 2:
        results["same_outputs"] = generated["direct"] == generated["explicit"]
    return results
