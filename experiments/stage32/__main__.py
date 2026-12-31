"""Cross-check memory drafts against fresh --events runs from the same source bytes."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from xumi_tools.assist import assess, Diagnostic, digest, session
from xumi_tools.project import ProjectError, resolve
from . import hub, pipe, relay, inject, pin_test_copy


def independent(compiler, args, patches):
    """Use isolated CLI with no expectations. Keep all raw values for a second comparison."""
    top = args["top"]
    if top.suffix == ".toml":
        project = resolve(top, compiler=compiler)
        top, libs, libraries, params = project.source, project.libs, project.libraries, project.params
    else:
        libs, libraries, params = args["libs"], {}, {}
    cmd = [compiler, top]
    for path in libs:
        cmd.extend(("--lib", path))
    for key, value in libraries.items():
        cmd.extend(("--library", f"{key}={value}"))
    for key, value in params.items():
        cmd.extend(("-P", f"{key}={value}"))
    rows = list(map(json.loads, args["events"].read_text().splitlines()))
    data = "".join(json.dumps({"inputs": r["inputs"]})+"\n" for r in rows)
    inputs = args["events"].with_name("inputs.jsonl")
    inputs.write_text(data)
    # A separate, unchecked session lets us compare every event against the
    # on-disk run even though assess intentionally retains only summaries.
    request = dict(version=1, top=str(top), events=str(inputs), libs=list(map(str, libs)), params=params,
                   libraries={k: str(v) for k, v in libraries.items()},
                   overlays={str(path): draft.read_text() for path, draft in patches.items()})
    reply, = session(compiler, [request])
    saved = {path: path.read_bytes() for path in patches}
    try:
        for path, draft in patches.items():
            path.write_bytes(draft.read_bytes())
        raw = subprocess.check_output([*cmd, "--events", "-", "--batch-size", "79"],
                                      input=data.encode(), timeout=45)
    finally:
        for path, value in saved.items():
            path.write_bytes(value)
    trace = list(map(json.loads, raw.splitlines()))
    if not reply["ok"] or reply["trace"] != trace:
        raise ValueError("different in-memory and on-disk events")
    if trace.pop() != dict(checked=0, engine="interpreter", events=len(rows), status="ok"):
        raise ValueError("bad completion")
    pins, bits = {}, set()
    for n, (expected, sample) in enumerate(zip(rows, trace, strict=True), 1):
        if sample["event"] != n or expected["expect"].keys() != sample["after"].keys():
            raise ValueError("incomplete event")
        for pin, want in expected["expect"].items():
            got = sample["after"][pin]
            if want != got:
                pins[n, pin] = (want, got)
                bits.update((n, pin, i) for i in range((want ^ got).bit_length()) if (want ^ got) >> i & 1)
    return pins, bits, sha256(raw).hexdigest()


def compare(report, original, trial):
    pins, bits, _ = trial
    if report["differences"] != len(pins):
        raise ValueError("wrong mismatch count")
    expected = report["first"]
    if pins:
        event = min(k[0] for k in pins)
        if (expected["sample"] != event or expected["phase"] != "after"
                or pins[event, expected["signal"]] != (expected["expected"], expected["actual"])):
            raise ValueError("wrong first mismatch")
        group = {key: data for key, data in pins.items() if key[0] == event}
        if group != {(item["sample"], item["signal"]): (item["expected"], item["actual"])
                     for item in report["first_event_differences"]}:
            raise ValueError("lost simultaneous mismatch")
    elif expected is not None:
        raise ValueError("spurious mismatch")
    if original is not None:
        for actual, before, after in ((report, set(original[0]), set(pins)),
                                      (report["bits"], original[1], bits)):
            for key, group in (("resolved", before-after), ("remaining", before & after),
                               ("introduced", after-before)):
                if actual[key]["count"] != len(group):
                    raise ValueError(f"wrong {key} count")


def run(compiler, work, prepare, *options):
    args, changes = prepare(work, *options)
    clean = assess(compiler, **args)
    if clean["simulation"]["differences"]:
        raise ValueError("baseline failed")
    patches = inject(work, changes)
    if args["top"].suffix == ".toml":
        try:
            assess(compiler, **args)
        except ProjectError as exc:
            if exc.code != "E_LOCK":
                raise
        else:
            raise ValueError("stale package accepted")
        pin_test_copy(args["top"], compiler)
    bundle, prev = work/"failure.json", work/"report.json"
    original = assess(compiler, **args, capture=bundle)
    prev.write_text(json.dumps(original))
    sim = original["simulation"]
    cold = independent(compiler, args, {})
    compare(sim, None, cold)
    if not original["reproduced"] or not cold[0]:
        raise ValueError("missing counterexample")
    report = {k: sim[k] for k in ("samples", "observations", "projected_unknown", "differences",
                                  "first", "first_event_differences", "by_pin", "omitted_groups")}
    report.update(stimulus=original["stimulus"], paired_trace=cold[2], bits=len(cold[1]), edits={})
    for file, old, _, name in changes:
        patch = {file: patches[file]}
        draft = assess(compiler, **args, baseline=prev, replace=patch)
        result = draft["candidate"]
        if draft["simulation"] != sim:
            raise ValueError("editing affected the base")
        trial = independent(compiler, args, patch)
        compare(result, cold, trial)
        site = sim["possible_drivers"].get(name)
        line = patch[file].read_text().split(old)[0].count("\n")+1
        matches = []
        if site and site["driver"]["file"] == str(file) and line in site["expression_lines"]:
            for index, mask in site["witness_bits"].items():
                witness = sim["witnesses"][int(index)]
                key = witness["sample"], witness["signal"]
                fixed = [b for i, pin, b in cold[1]-trial[1] if (i, pin) == key]
                if fixed:
                    matches.append(dict(event=key[0], signal=key[1], source_bits=mask,
                                        driver_events=site["driver_events"][index], stops=witness["stops"]))
                    break
        record = dict(site=name, line=line, matching_witness=matches[0] if matches else None,
                      trace=trial[2], first=result["first"], differences=len(trial[0]))
        for label in ("resolved", "remaining", "introduced"):
            record[label] = dict(pins=result[label]["count"], bits=result["bits"][label]["count"])
        report["edits"][file.name] = record
    merged = assess(compiler, **args, baseline=prev, replace=patches)["candidate"]
    trial = independent(compiler, args, patches)
    compare(merged, cold, trial)
    if trial[0] or assess(compiler, **args, baseline=prev)["simulation"] != sim:
        raise ValueError("combined repair or withdrawal failed")
    report["merged_trace"] = trial[2]
    for path, value in patches.items():
        path.write_bytes(value.read_bytes())
    pin_test_copy(args["top"], compiler)
    if assess(compiler, **args) != clean:
        raise ValueError("restored source does not match original")
    try:
        assess(compiler, **args, baseline=prev)
    except Diagnostic as error:
        if error.detail["code"] != "E_STALE":
            raise
    else:
        raise ValueError("stale report accepted")
    stale = subprocess.run([compiler, "--replay-bundle", bundle, "--verify-files"], capture_output=True, timeout=30)
    if not stale.returncode or json.loads(stale.stdout)["diagnostic"]["code"] != "E_STALE":
        raise ValueError("stale bundle accepted")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--record", type=new_report, metavar="NEW_FILE")
    mode.add_argument("--verify", action="store_true")
    compiler_args = cli.parse_args()
    compiler = compiler_args.compiler.resolve(strict=True)
    result = dict(compiler=digest(compiler), cases={})
    names = ("directed", "interrupt", "fast_sensor", "fast_host", "skew", "sweep")
    for name, prepare, *options in [("PipeAdd", pipe), ("Relay", relay),
                                    *(("SampleHub/"+k, hub, k) for k in names)]:
        with TemporaryDirectory() as tmp:
            r = run(compiler, Path(tmp), prepare, *options)
            result["cases"][name] = r
            print(name, r["samples"], r["differences"], r["bits"], r["first"],
                  {k: (v["differences"], bool(v["matching_witness"])) for k, v in r["edits"].items()},
                  flush=True)
    if digest(compiler) != result["compiler"]:
        raise ValueError("compiler changed during tests")
    path = Path(__file__).with_name("results.json")
    if compiler_args.record:
        save_report(compiler_args.record, json.dumps(result, indent=2, sort_keys=True) + "\n")
    if compiler_args.verify:
        old = json.loads(path.read_text())
        if old["compiler"] != result["compiler"]:
            print("archive compiler", old["compiler"])
        if old | {"compiler": result["compiler"]} != result:
            raise ValueError("different replay or repair coverage")
    print("compiler", result["compiler"])


if __name__ == "__main__":
    main()
