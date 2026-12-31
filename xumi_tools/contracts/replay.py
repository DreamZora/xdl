"""Check a finite prefix using the requested source revision and interpreter."""

from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import shutil

from .. import ir
from ..observe import temporal
from ..observe.points import _masked
from ..verify import formal, trials
from . import monitor
from .monitor import Contract, binding, inspect

FORMAT = "xumi-stream-prefix-v1"
MAX_ROWS = 100_000


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def decode(text):
    return json.loads(text, object_pairs_hook=unique)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(obj):
    return sha256(encode(obj).encode()).hexdigest()


def file_digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def snapshot(command, params):
    # The source inventory includes imported implementations and declarations.
    inventory = decode(formal.run([*command, "--emit", "sources"]))
    signature = decode(formal.run([*command, *params, "--emit", "signature"]))
    if inventory["format"] != "xumi-sources-v1" or signature["format"] not in ir.SIGNATURE_FORMATS:
        raise ValueError("unexpected compiler format")
    files = {item["path"]: item["sha256"] for item in inventory["files"]}
    tools = [Path(__file__).with_name("__main__.py"), __file__, monitor.__file__,
             temporal.__file__, Path(temporal.__file__).with_name("points.py"),
             formal.__file__, trials.__file__, ir.__file__]
    revision = dict(compiler=file_digest(command[0]), sources=files, inventory=digest(inventory),
                    signature=digest(signature), arguments=[*command[1:], *params],
                    checker=digest([file_digest(path) for path in tools]))
    return signature, revision


def check_pins(pins, widths):
    if not isinstance(pins, dict) or pins.keys() - widths.keys():
        raise ValueError("unexpected output field")
    for key, value in pins.items():
        if value is not None and (type(value) is not int or not 0 <= value < 1 << widths[key]):
            raise ValueError(f"invalid {key}={value}")


def simulate(command, signature, mode, requests):
    if mode not in ("sim", "events") or not isinstance(requests, list) or not 1 <= len(requests) <= MAX_ROWS:
        raise ValueError(f"need 1..{MAX_ROWS} samples or events")
    inputs = {k: v["width"] for k, v in signature["inputs"].items()
              if mode == "events" or v["type"] != "clock"}
    outputs = {k: v["width"] for k, v in signature["outputs"].items()}
    lines = []
    for n, row in enumerate(requests, 1):
        if not isinstance(row, dict) or row.keys() - {"inputs", "expect", "before"}:
            raise ValueError(f"unexpected row {n}")
        trials.validate(row["inputs"], inputs)
        if "before" in row and (n == 1 or mode == "events"):
            raise ValueError(f"no before field at {mode} row {n}")
        for key in ("expect", "before"):
            if key in row:
                check_pins(row[key], outputs)
        # A reference failure must not hide a simultaneous stream assertion.
        lines.append(encode(dict(inputs=row["inputs"])) + "\n")
    flags = ["--known-bits"] if mode == "events" else []
    output = formal.run([*command, "--" + mode, "-", *flags, "--engine", "interpreter",
                         "--batch-size", "256"], stdin="".join(lines))
    results = [decode(line) for line in output.splitlines()]
    key = "event" if mode == "events" else "sample"
    summary = dict(engine="interpreter", status="ok", checked=0, **{key+"s": len(requests)})
    if len(results) != len(requests)+1 or results.pop() != summary:
        raise RuntimeError("incomplete interpreter run")
    for n, row in enumerate(results, 1):
        if row[key] != n:
            raise RuntimeError("invalid sample order")
        if mode == "events":
            partial = {}
            for name, bits in row["after"].items():
                width = outputs[name]
                value, mask = _masked(bits, width)
                if mask != (1 << width) - 1:
                    partial[name] = bits
                    value = None
                row["after"][name] = value
            if partial:
                row["partial"] = partial
        for phase in (("after",) if mode == "events" else ("before", "after")):
            if phase == "before" and n == 1:
                if row[phase] is not None:
                    raise RuntimeError("unexpected initial observation")
                continue
            check_pins(row[phase], outputs)
            if row[phase].keys() != outputs.keys():
                raise RuntimeError("missing output")
    return results


def read_capture(path):
    raw = decode(path.read_text())
    saved = raw["prefix"]
    if (raw["format"] != FORMAT or raw["sha256"] != digest(saved)
            or not isinstance(saved["revision"], dict)
            or saved["mode"] not in ("events", "sim")):
        raise ValueError("invalid prefix format or digest")
    return saved


def execute(command, params, *, mode=None, requests=None, spec=None, capture=None, replay=None):
    """Never execute a command loaded from a prefix. Require local source arguments."""
    compiler = shutil.which(command[0])
    if compiler is None:
        raise FileNotFoundError(command[0])
    command = [str(Path(compiler).resolve()), *map(str, command[1:])]
    signature, revision = snapshot(command, params)
    if replay:
        if capture or spec:
            raise ValueError("replay uses the stored contract and cannot capture")
        saved = read_capture(replay)
        if saved["revision"] != revision:
            changed = [k for k, v in revision.items() if saved["revision"].get(k) != v]
            raise ValueError("stale snapshot: " + ", ".join(changed))
        if requests is not None and (mode != saved["mode"] or digest(requests) != saved["stimulus"]):
            raise ValueError("stale stimulus")
        mode, requests = saved["mode"], saved["requests"]
        spec = Contract(**saved["contract"])
    if not spec or not mode:
        raise ValueError("need --sim or --events and an output contract")
    binding(signature, spec, mode)
    trace = simulate([*command, *params], signature, mode, requests)
    if snapshot(command, params)[1] != revision:
        raise ValueError("inputs changed during replay")
    result = inspect(signature, spec, mode, requests, trace)
    if mode == "events" and result["first"]:
        first = result["first"]
        partial = trace[first["index"]-1].get("partial", {})
        if first["field"] in partial:
            first["bits"] = partial[first["field"]]
    stop = result["bound"]["rows"]
    evidence = dict(contract=asdict(spec), revision=revision, mode=mode, result=result,
                    requests=requests[:stop], trace=trace[:stop],
                    stimulus=saved["stimulus"] if replay else digest(requests))
    if replay and (not result["first"] or encode(saved) != encode(evidence)):
        raise ValueError("first difference or prefix did not reproduce")
    report = dict(kind="finite_trace", engine="interpreter", mode=mode, revision=revision,
                  contract=asdict(spec), simulated=len(trace), stimulus=digest(requests),
                  trace=digest(trace), **result)
    if replay:
        report["reproduced"] = True
    if result["first"]:
        report["prefix_sha256"] = digest(evidence)
        if capture:
            with capture.open("x") as f:
                print(encode(dict(format=FORMAT, sha256=digest(evidence), prefix=evidence)), file=f)
    return report
