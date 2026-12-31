"""Check inspection wiring and the hand-written pre- and post-edge observations."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
LEAF = Path("lib/plant/first_fault.xum")


def stimulus(samples, shared):
    """Unpack hand-written observations. Code zero is distinct from an empty slot."""
    previous = None
    lines = []
    for rst, ack_all, east, west, separate, common in samples:
        inputs = dict(rst=rst, ack_all=ack_all)
        outputs = {}
        for station, values, pending in zip(
                ("east", "west"), (east, west), common if shared else separate, strict=True):
            for name, value in zip(("code", "target", "inspect", "ack"), values, strict=True):
                inputs[f"{station}_{name}"] = value
            outputs[f"{station}_pending"] = int(pending is not None)
            outputs[f"{station}_saved"] = pending if pending is not None else 0
        row = dict(inputs=inputs, expect=outputs)
        if previous is not None:
            row["before"] = previous
        lines.append(json.dumps(row) + "\n")
        previous = outputs
    return "".join(lines)


def replay(compiler):
    samples = json.loads((HERE / "samples.json").read_text())
    traces = [stimulus(samples, shared) for shared in (False, True)]
    with TemporaryDirectory() as directory:
        tmp = Path(directory)
        shutil.copytree(HERE / "lib", tmp / "lib")
        top = tmp / "inspection.xum"
        leaf = tmp / LEAF
        original = (HERE / top.name).read_text()
        fault = leaf.read_text()
        source = [top, "--library-root", tmp / "lib"]

        def run(command, *errors, trace=None):
            proc = subprocess.run(command, text=True, capture_output=True, input=trace, timeout=20)
            diagnostic = proc.stderr.strip().replace(directory + "/", "")
            if proc.returncode != int(bool(errors)) or any(e not in diagnostic for e in errors):
                raise AssertionError((command, errors, proc.returncode, diagnostic))
            return diagnostic if errors else proc.stdout

        def check_command(path):
            return [sys.executable, "-m", "xumi_tools", "wiring", "check",
                    path, *source, "--compiler", compiler]

        def wiring(reject=None, *, contract="wiring.json"):
            path = tmp / contract
            command = check_command(path)
            if reject:
                endpoint, position, want, got = reject
                return run(command, "E_WIRING:", f"inspection.{endpoint} declared at ",
                           f"expression at inspection.xum:{position}:",
                           f"expected inspection.{want} (", f"got inspection.{got} (")
            report = json.loads(run(command))
            spec = json.loads(path.read_text())
            if (report["complete"] != spec["complete"]
                    or report["checked"].keys() != spec["checks"].keys()):
                raise AssertionError("incomplete endpoint report")
            return report

        def simulate(mismatch=None, *, shared=False):
            command = [compiler, *source, "--sim", "-"]
            if mismatch:
                return run(command, f"E_MISMATCH: sample {mismatch}", trace=traces[shared])
            summary = json.loads(run(command, trace=traces[shared]).splitlines()[-1])
            if summary != dict(checked=len(samples), samples=len(samples),
                               engine="interpreter", status="ok"):
                raise AssertionError(summary)
            return summary

        contract = (HERE / "wiring.json").read_text()
        (tmp / "wiring.json").write_text(contract)
        top.write_text(original)
        baseline = wiring()
        normal = simulate()
        fields = [pin["field"] for pin in baseline["checked"].values() if "field" in pin]
        if len(fields) != 24 or any(f["role"] != "sink" for f in fields):
            raise AssertionError(fields)
        results = dict(endpoints=len(baseline["checked"]), sink_fields=len(fields),
                       separate=normal, edits={})

        def restore():
            top.write_text(original)
            leaf.write_text(fault)
            if wiring() != baseline or simulate() != normal:
                raise AssertionError("restoration changed the wiring report or observations")
            return True

        # The initial draft used an internal name reserved by a flattened input pin.
        def draft(text):
            return text.replace("clear_east", "east_ack").replace("clear_west", "west_ack")

        top.write_text(draft(original))
        (tmp / "wiring.json").write_text(draft(contract))
        results["first_draft"] = run(check_command(tmp / "wiring.json"),
                                     "inspection.xum:12:13: E_DUP: duplicate declaration of east_ack")
        (tmp / "wiring.json").write_text(contract)
        results["first_draft_restored"] = restore()

        def variant(name, endpoint, rule):
            spec = json.loads(contract)
            if rule is None:
                del spec["checks"][endpoint]
            else:
                spec["checks"][endpoint] = rule
            (tmp / name).write_text(json.dumps(spec))

        variant("ports_only_west.json", "inspection.clear_west", None)
        variant("reordered.json", "inspection.clear_west", ["bind", 1, ["|", "ack_all", "west.ack"]])
        variant("common.json", "inspection.right.item.target", ["input", 4, "east.target"])
        for name, old, new, reject, mismatch in [
            ("code", "west.code", "east.code",
             ("right.item.code", "18:30-34", "west.code", "east.code"),
             "2 phase=after signal=west_pending expected=0 actual=1"),
            ("inspect", "west.inspect", "east.inspect",
             ("right.item.inspect", "19:33-40", "west.inspect", "east.inspect"),
             "3 phase=after signal=west_pending expected=0 actual=1"),
            ("ack", "item.ack = clear_east", "item.ack = clear_west",
             ("left.item.ack", "16:53-63", "clear_east", "clear_west"),
             "5 phase=after signal=east_saved expected=9 actual=0"),
            ("readback", "right.item.saved", "left.item.saved",
             ("west.saved", "23:33-43", "right.item.saved", "left.item.saved"),
             "4 phase=after signal=west_saved expected=2 actual=0"),
            ("indirect", "west.ack | ack_all", "east.ack | ack_all",
             ("clear_west", "13:31-34", "west.ack", "east.ack"),
             "5 phase=after signal=west_saved expected=2 actual=3"),
            ("equivalent", "west.ack | ack_all", "ack_all | west.ack",
             ("clear_west", "13:26-33", "west.ack", "ack_all"), None),
            ("arguments", "item.code = west.code, item.target = west.target",
             "item.target = west.target, item.code = west.code", None, None),
            ("common", "west.target", "east.target",
             ("right.item.target", "18:55-61", "west.target", "east.target"),
             "2 phase=after signal=west_pending expected=0 actual=1"),
            ("zero", "(item.code != item.target)", "(item.code != item.target) & (item.code != 0)",
             None, "2 phase=after signal=east_pending expected=1 actual=0"),
        ]:
            path = leaf if name == "zero" else top
            text = path.read_text()
            if text.count(old) != 1:
                raise AssertionError((path, old))
            path.write_text(text.replace(old, new))
            report = wiring(reject)
            row = results["edits"][name] = dict(
                change=[old, new], wiring=report if reject else len(report["checked"]),
                simulation=simulate(mismatch))
            if name == "indirect":
                row["without_west_bind"] = len(wiring(contract="ports_only_west.json")["checked"])
            if name == "equivalent":
                row["reordered_contract"] = len(wiring(contract="reordered.json")["checked"])
            if name == "common":
                row["common_contract"] = len(wiring(contract="common.json")["checked"])
                row["common_simulation"] = simulate(shared=True)
                top.write_text(original)
                row["reverse_wiring"] = wiring(
                    ("right.item.target", "18:55-61", "east.target", "west.target"),
                    contract="common.json")
                row["reverse_simulation"] = simulate(
                    "2 phase=after signal=west_pending expected=1 actual=0", shared=True)
            row["restored"] = restore()
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="target/release/xumi")
    print(json.dumps(replay(parser.parse_args().compiler), indent=2))
