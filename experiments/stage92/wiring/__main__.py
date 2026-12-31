"""Replay source edits against independent endpoint contracts and cycle expectations."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from ...stage91.composition import expected, vectors

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parents[1] / "stage91/composition/fixture"
EXAMPLES = HERE.parents[2] / "examples"


def run(args, *errors):
    proc = subprocess.run(args, text=True, capture_output=True, timeout=20)
    if proc.returncode != int(bool(errors)) or not all(e in proc.stderr for e in errors):
        raise AssertionError((list(map(str, args)), errors, proc.returncode, proc.stderr))
    return proc


def replace(text, old, new):
    if text.count(old) != 1:
        raise AssertionError(f"expected one match for {old!r}")
    return text.replace(old, new)


def stimulus(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def pipeline():
    for inputs, output in zip(vectors(3), expected(3, 3)):
        row = dict(inputs=inputs, expect=output["after"])
        if output["before"] is not None:
            row["before"] = output["before"]
        yield row


def replay(compiler):
    results = {}
    with TemporaryDirectory() as directory:
        tmp = Path(directory)

        def exercise(name, original, flags, trace, count, edits):
            file = tmp / original.name
            source = original.read_text()
            contract = HERE / f"{name}.json"
            command = [compiler, file, *flags]

            def check(*errors, spec=contract):
                p = run([sys.executable, "-m", "xumi_tools", "wiring", "check", spec,
                         file, *flags, "--compiler", compiler], *errors)
                if errors:
                    if p.stdout:
                        raise AssertionError("invalid wiring must not emit a successful report")
                    return
                report = json.loads(p.stdout)
                if set(report["checked"]) != set(json.loads(spec.read_text())["checks"]):
                    raise AssertionError("incomplete contract report")
                return report

            def simulate(mismatch=None, stimulus=trace):
                errors = [f"E_MISMATCH: sample {mismatch}"] if mismatch else []
                p = run([*command, "--sim", stimulus], *errors)
                if not errors:
                    summary = json.loads(p.stdout.splitlines()[-1])
                    if summary != dict(samples=count, checked=count, engine="interpreter", status="ok"):
                        raise AssertionError(summary)

            file.write_text(source)
            base = check()
            simulate()
            result = results[name] = dict(samples=count, endpoints=len(base["checked"]), edits=[])
            for old, new, error, mismatch in edits:
                file.write_text(replace(source, old, new))
                if error:
                    target, position, want, got = error
                    check("E_WIRING:", f"{target} declared at ", f"expression at {file}:{position}",
                          f"expected {want} (", f"got {got} (")
                else:
                    check()
                simulate(mismatch)
                file.write_text(source)
                if check() != base:
                    raise AssertionError(f"restored report changed for {name} after {old}")
                simulate()
                result["edits"].append(dict(change=[old, new], rejection=error,
                                            first_difference=mismatch, restored=True))
            if name == "route":
                alternate_route(tmp, command, check, simulate, source)
                result["alternate"] = "left"
                result["verified"] = ["map", "sv", "v"]

        exercise("pipeline", FIXTURE / "Top.xum",
                 ["--library-root", FIXTURE / "blocks", "--library-root", FIXTURE / "storage",
                  "-P", "W=3", "-P", "N=3"], stimulus(tmp / "pipeline.jsonl", pipeline()), 15, [
            ("b.ready=dst.ready", "b.ready=src.valid",
             ["Top.mirror.b.ready", "17:76-81", "Top.dst.ready", "Top.src.valid"],
             "3 phase=after signal=mirror_data expected=13 actual=10"),
            ("b.ready=back[i]", "b.ready=v[i]",
             ["Top.u[1].b.ready", "14:52-53", "Top.back[1]", "Top.v[1]"],
             "3 phase=before signal=src_ready expected=0 actual=1"),
            ("a.valid=v[i]", "a.valid=src.valid",
             ["Top.u[1].a.valid", "14:42-47", "Top.v[1]", "Top.src.valid"],
             "2 phase=after signal=dst_valid expected=0 actual=1"),
            ("a.data=d[i], a.valid=v[i], b.ready=back[i]",
             "b.ready=back[i], a.valid=v[i], a.data=d[i]", None, None),
            ("out data:uint[W], out valid:bit, in ready:bit",
             "in ready:bit, out valid:bit, out data:uint[W]", None, None),
        ])
        exercise("uart", EXAMPLES / "uart/UartTx.xum", ["--lib", EXAMPLES / "fifo2/next.xum"],
                 EXAMPLES / "uart/short.jsonl", 33, [
            ("ready_out = take", "ready_out = finish",
             ["UartTx.queue.ready_out", "20:66-72", "UartTx.take", "UartTx.finish"],
             "3 phase=after signal=ready_in expected=1 actual=0"),
            ("valid_in = valid_in", "valid_in = take",
             ["UartTx.queue.valid_in", "19:68-72", "UartTx.valid_in", "UartTx.take"], None),
            ("phase == DIV - 1", "phase == DIV - 2", None,
             "21 phase=after signal=tx expected=0 actual=1"),
        ])
        exercise("route", HERE / "Route.xum", ["--library-root", FIXTURE / "storage"],
                 stimulus(tmp / "route.jsonl", route_rows(14)), 2, [
            ("d=right", "d=left", ["Route.saved.d", "5:64-68", "Route.right", "Route.left"],
             "2 phase=after signal=q expected=14 actual=9"),
            ("load=1, d=right", "d=right, load=1", None, None),
        ])
        check_notice(tmp, compiler)
    return results


def route_rows(value):
    return [dict(inputs=dict(rst=1, left=0, right=0), expect=dict(q=0)),
            dict(inputs=dict(rst=0, left=9, right=14), expect=dict(q=value))]


def alternate_route(tmp, command, check, simulate, source):
    """Accept a deliberate reroute only under a second explicit contract."""
    file = command[1]
    signals = json.loads(run([*command, "--emit", "ir"]).stdout)["definitions"]["Route"]["signals"]
    layout = signals["left"]["layout"]
    if (layout["name"], layout["width"]) != ("Word", 4) or layout != signals["right"]["layout"]:
        raise AssertionError("expected two ports of the same Word type")

    verify = [*command]
    for fmt in ("map", "sv", "v"):
        path = tmp / ("Route." + fmt)
        verify.extend(["--verify-" + fmt, path])

    def inspect(source_name):
        for fmt in ("map", "sv", "v"):
            artifact = run([*command, "--emit", fmt]).stdout
            if fmt == "map":
                pin = json.loads(artifact)["definitions"]["Route"]["instances"]["saved"]["pins"]["d"]
                if pin["references"] != [source_name]:
                    raise AssertionError(pin)
            (tmp / ("Route." + fmt)).write_text(artifact)
        if json.loads(run(verify).stdout)["verified"] != ["map", "sv", "v"]:
            raise AssertionError("incomplete RTL verification")

    inspect("right")
    spec = tmp / "left.json"
    alternate = json.loads((HERE / "route.json").read_text())
    alternate["checks"]["Route.saved.d"][2] = "left"
    spec.write_text(json.dumps(alternate))
    file.write_text(replace(source, "d=right", "d=left"))
    run(verify, "E_STALE_MAP")
    checked = check(spec=spec)["checked"]["Route.saved.d"]
    if (not checked["binding"].endswith("Route.xum:5:62-63") or
            not checked["references"][0].startswith("Route.left (")):
        raise AssertionError(checked)
    simulate(stimulus=stimulus(tmp / "left.jsonl", route_rows(9)))
    inspect("left")
    file.write_text(source)
    run(verify, "E_STALE_MAP")
    check("E_WIRING:", "expected Route.left", "got Route.right", spec=spec)
    check()
    simulate()


def check_notice(tmp, compiler):
    storage = shutil.copytree(FIXTURE / "storage", tmp / "storage")
    register = storage / "parts/Register.xum"
    register.write_text(replace(register.read_text(), "out q:Word) {",
                                "out q:Word) @verified(W == 4) {"))
    p = run([sys.executable, "-m", "xumi_tools", "wiring", "check", HERE / "route.json",
             HERE / "Route.xum", "--library-root", storage, "--compiler", compiler])
    if p.stderr.count("NOTICE N_UNVERIFIED_PARAMS:") != 1 or "Route.saved" not in p.stderr:
        raise AssertionError(p.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default=os.getenv("XUMI", "target/release/xumi"))
    args = parser.parse_args()
    print(json.dumps(replay(args.compiler), indent=2))
