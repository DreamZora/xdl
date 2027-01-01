"""Check two-clock UP5K evidence from each physical task and inject failures in copies."""
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from experiments.stage154.check import check, checked, inject, vectors

__all__ = ["audit", "vectors"]


def summarize(delivery, result):
    primary = result["timing"]
    joint = primary["joint"]
    ram, product = (joint["blocks"][k] for k in ("ram", "product"))
    check(result["selected_checks_passed"] and result["model"]["status"] == "elaborated"
          and result["binding"] == "checked" and not joint["missing"], result)
    check(ram["observed_arcs"] == 16 and ram["observed_pins"] == 50
          and ram["observed_checks"] == 100 and product["observed_arcs"] == 204,
          joint["blocks"])
    check(ram["source"]["at"]["line"] == 12 and product["source"]["at"]["line"] == 16,
          joint["blocks"])
    check([c["name"] for c in joint["crossings"]] == ["ack"]
          and len(joint["crossings"][0]["stages"]) == 3, joint["crossings"])
    report = json.loads((delivery / "report.json").read_text())
    delays = {}
    for timing, pins in ((primary, 16), (joint["secondary"], 1)):
        event = timing["event"]
        path, = [p for p in report["critical_paths"] if p["from"] == p["to"] == event]
        delay = sum(round(1000 * s["delay"]) for s in path["path"])
        check(timing["status"] == "met" and timing["frequency_hz"] == 20_000_000
              and timing["critical_ps"] == delay and timing["slack_ps"] == 50_000 - delay
              and timing["measured_pins"] == pins == timing["required_pins"], timing)
        delays[event] = delay
    for view in ("mapped", "packed"):
        check((delivery / f"{view}.log").read_text().splitlines()[0] == "PASS samples=2399 writes=121",
              (delivery, view))
    return dict(critical_ps=delays, hold=joint["hold"], external_io=joint["external_io"],
                dsp_arcs=product["observed_arcs"], ram_arcs=ram["observed_arcs"],
                ram_pins=ram["observed_pins"], ram_checks=ram["observed_checks"],
                mapped_samples=2399, routed_samples=2399, decoded_replay="not_run")


def audit(cmd, work, tools):
    def inspect(folder, **kwargs):
        return checked(cmd, "coverage", "package/coverage.toml", "--receipt", folder / "task.json",
                       "--model-root", work, "--elaborate", "--iverilog", tools["iverilog"],
                       "--yosys", tools["yosys"], **kwargs)

    routes = {}
    for seed in ("1", "7", "41"):
        folder = work / seed
        result = inspect(folder)
        check(result == json.loads((folder / "coverage.json").read_text()), (seed, "coverage drift"))
        routes[seed] = summarize(folder, result)

    with TemporaryDirectory(dir=work) as tmp:
        copy = Path(tmp) / "route"
        shutil.copytree(work / "41", copy)
        report = copy / "report.json"
        good = report.read_bytes()
        other = (work / "7" / "report.json").read_bytes()
        check(good != other, "need two distinct seed reports")
        report.write_bytes(other)
        inspect(copy, status=2, error="task receipt does not bind report.json")
        report.write_bytes(good)

        # A reissued task receipt must not let missing timing arcs pass.
        lines = (copy / "routing.sdf").read_bytes().splitlines(keepends=True)
        kept = [line for line in lines if b"(IOPATH A_0 O_0 " not in line]
        check(len(kept) + 1 == len(lines), "expected one A_0 -> O_0 arc")
        with inject(copy, "routing.sdf", b"".join(kept)):
            failed = inspect(copy, status=1)
            timing = failed["timing"]
            missing = timing["joint"]["missing"]
            check(not failed["selected_checks_passed"] and timing["status"] == "incomplete"
                  and len(missing) == 1 and "A_0->O_0" in missing[0], timing)
        restored = inspect(copy)
        check(restored["selected_checks_passed"] and summarize(copy, restored) == routes["41"],
              "failed to recover the original coverage report")
    return dict(routes=routes, rejected=["mixed_seed_report", missing[0]], recovered=True)
