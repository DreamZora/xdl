"""Produce an isolated native image, then independently recover it using Peppercorn."""
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage175.native.run import implement as isolated
from .connect import Replay
from .frames import config_bits, unpack

HERE = Path(__file__).resolve().parent
PART, PACKAGE = "ccgm1a1", "fbga324"
MODEL = Path("/usr/share/yosys/gatemate/cells_sim.v")


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def save(path, data):
    save_report(new_report(path), json.dumps(data, indent=2, sort_keys=True) + "\n")


def read(path):
    return json.loads(path.read_bytes())


def signature(pins):
    profile = read(pins)
    require((profile["part"], profile["package"]) == (PART, PACKAGE), "wrong part/package")
    return profile["pins"]


def implement(xumi, data, pins, project, seed, out, *, reject=False):
    # Mount a new directory containing only the named design's own inputs
    # and constraints. Don't expose the checkout, host tools or prior outputs.
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for source in project.parent.iterdir():
            if source.suffix in (".xum", ".xumt", ".hex", ".toml"):
                shutil.copyfile(source, root / source.name)
        shutil.copyfile(pins, root / "pins.json")
        result = isolated(xumi, data, root, project.name, out, seed, reject=reject)
    if reject:
        return result
    report = read(out / "report.json")
    require(report["implementation"] == "native" and report["board"] == "not_run"
            and report["timing"] == "not_verified" and report["status"] == "ok"
            and report["seed"] == seed and report["pins"] == signature(pins)
            and (report["part"], report["package"]) == (PART, PACKAGE), report)
    return report


def reference(cmd, work, *, fail=False):
    result = subprocess.run(cmd, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, timeout=60)
    with (work / "reference.log").open("a") as log:
        print(cmd[0], *cmd[1:], result.returncode, result.stdout, file=log)
    require((result.returncode != 0) == fail, (cmd, result.returncode, result.stdout[-1500:]))
    return result.stdout


def decode(image, pins, top, bench, out, *, reject=None, probe=False):
    """This entry takes no device pack, production layout, circuit or routing as input."""
    out.mkdir()
    gm = Path(os.environ["XUMI_GM_ROOT"]).resolve(strict=True)
    if str(gm / "gatemate") not in sys.path:
        sys.path.insert(0, str(gm / "gatemate"))
    shutil.copyfile(image, out / "input.bit")
    shutil.copyfile(bench, out / "bench.v")
    reference([gm / "bin/gmunpack", "input.bit", "decoded.txt"], out)
    view = Replay((out / "decoded.txt").read_text(), signature(pins))
    # gmunpack omits all-zero BRAM contents. Only restore such an
    # omitted section if the raw image contains an explicit 5,120-byte FRAM.
    _, payloads = unpack(out / "input.bit")
    require(view.rams.keys() == payloads.keys(), "missing or extra RAM frames")
    for loc, payload in payloads.items():
        if loc not in view.init and not any(payload):
            view.init[loc] = payload
        require(view.init.get(loc) == payload, f"decoded RAM differs at {loc}")
    source = view.recover(top)
    save_report(new_report(out / "replay.v"), source)
    # In the 2048 x 10 public sample also verify write-clock edges,
    # per-bit masks and stored words *inside* the primitive model.
    extra = []
    if probe:
        require(r"dut.\cells.0.0 " in bench.read_text(), "missing RAM probe")
        (x, y), = view.rams
        instance = f"dut.bram_{33+32*x}_{1+16*y}"
        test = (out / "bench.v").read_text().replace(r"dut.\cells.0.0 ", instance)
        (out / "bench.v").write_text(test)
        extra.append("-DMAPPED")
    compile_args = ["/usr/bin/iverilog", "-g2012", *extra, "-s", "bench", "-o", "model.vvp",
                    MODEL, gm / "cpesim.v", "replay.v", "bench.v"]
    reference(compile_args, out)
    compiled = (out / "model.vvp").read_text()
    for model, expected in (("CC_BRAM_20K", len(view.rams)),
                            ("CPE_FF", view.counts["dff"]), ("CPE_L2T4", view.counts["lut"])):
        n = len(re.findall(rf'\.scope module, "[^"]+" "{model}"', compiled))
        require(n == expected, (model, expected, n))
    log = reference(["/usr/bin/vvp", "-N", "model.vvp"], out, fail=reject is not None)
    save_report(new_report(out / "replay.log"), log)
    if reject is not None:
        require(reject in log and "PASS " not in log, (reject, log))
    else:
        require(log.startswith("PASS ") and "ERROR" not in log and "FATAL" not in log, log)
    record = dict(clock=view.clock, counts=view.counts, pins=view.pins, recovered_wires=len(view.used),
                  observed_terminals=len(view.requests), routing="independent",
                  sites=sorted(view.sites), board="not_run", log=log)
    save(out / "observations.json", record)
    return record


def fixture(name, path):
    for suffix in (".xum", ".xumt", ".toml"):
        filename = name + suffix
        shutil.copyfile(HERE.parent / filename, path / filename)
    if name == "masked_bank":
        shutil.copyfile(HERE.parent / "table.hex", path / "table.hex")
    pins = {}
    for line in (HERE.parent / f"{name}.ccf").read_text().splitlines():
        port, pad = re.fullmatch(r'Pin_(?:in|out) "([^"]+)" Loc = "([^"]+)";', line).groups()
        pins[port] = pad
    require(len(pins) == (55 if name == "masked_bank" else 7), pins)
    source = HERE / f"{name}.pins.json"
    require(signature(source) == pins, "native and CCF assignments differ")
    shutil.copyfile(source, path / "pins.json")


def audit(data, image, pins, seed, result):
    from experiments.stage175.native.layout import audit_graph

    report = read(image.parent / "report.json")
    for kind in ("clock", "input", "output", "lut", "dff", "ram_hold_2048x10"):
        observed = result["counts"]["logic_lut" if kind == "lut" else kind]
        require(observed == report["resources"].get(kind, 0), (kind, observed, report["resources"]))
    require(result["clock"] == "clk", result["clock"])
    sites, check = audit_graph(data, image.parent, PART, PACKAGE, signature(pins), seed, config_bits(image))
    recovered = []
    for site in sites:
        if site["kind"] in ("dff", "lut"):
            half = {"U": 2, "L": 1}[site["name"].split("_")[-1]]
        elif site["kind"] == "ram_hold_2048x10":
            half = 0
        else:
            continue
        recovered.append((site["kind"], site["x"], site["y"], half))
    require(sorted(recovered) == result["sites"], ("physical position", recovered, result["sites"]))
    return check


def run_case(xumi, data, root, name):
    folder = root / name
    folder.mkdir()
    source = folder / "input"
    source.mkdir()
    fixture(name, source)
    pins = source / "pins.json"
    project = source / f"{name}.toml"
    bench = HERE.parent / f"{name}_tb.v"
    expected = f"PASS samples={4125 if name == 'masked_bank' else 24}"

    def replay(tag, seed=1, selected=pins, tb=bench):
        delivery = folder / tag
        print("Implement", name, tag, flush=True)
        report = implement(xumi, data, selected, project, seed, delivery)
        image = delivery / "image.bit"
        result = decode(image, selected, name, tb, folder / f"check-{tag}",
                        probe=name == "masked_bank")
        require(result["log"].splitlines()[0] == expected, result)
        summary = audit(data, image, selected, seed, result)
        print("Verified", name, tag, report["resources"], flush=True)
        return dict(seed=seed, resources=report["resources"], image_bytes=report["image_bytes"],
                    image_sha256=report["image_sha256"], revision=report["revision"], graph=summary,
                    readback=result, implementation=report["implementation"], timing=report["timing"])

    cases = {}
    for seed in (1, 7, 41):
        cases[str(seed)] = replay(str(seed), seed)
        save(folder / f"route-{seed}.json", cases[str(seed)])
    original = (folder / "1/image.bit").read_bytes()

    def first_difference(tag, reason):
        image = folder / tag / "image.bit"
        require(image.read_bytes() != original, f"{tag}: unchanged image")
        result = decode(image, pins, name, bench, folder / f"reject-{tag}", reject=reason)
        return result["log"].splitlines()[0]

    if name == "pulse_count":
        for fault in ("package", "clock"):
            altered = read(pins)
            if fault == "package":
                altered["package"] = "wrong"
            else:
                altered["pins"]["clk"] = "IO_SB_B8"
            bad = folder / f"{fault}.json"
            save(bad, altered)
            cases[fault] = implement(xumi, data, bad, project, 1, folder / f"invalid-{fault}", reject=True)

        require("wrong" in cases["package"] and "IO_SB_B8" in cases["clock"],
                (cases["package"], cases["clock"]))
        moved = read(pins)
        moved["pins"]["clk"] = "IO_SB_A7"
        save(folder / "moved-clock.json", moved)
        cases["moved_clock"] = replay("moved-clock", selected=folder / "moved-clock.json")
        require((folder / "moved-clock/image.bit").read_bytes() != original, "unchanged clock pad")
        swap = read(pins)
        sites = swap["pins"]
        sites["q[1]"], sites["q[0]"] = sites["q[0]"], sites["q[1]"]
        save(folder / "swap.json", swap)
        cases["swap"] = replay("swap", selected=folder / "swap.json")
        cases["swap"]["original_oracle"] = first_difference("swap", "after 1:")

        program = source / "pulse_count.xum"
        old = program.read_text()
        require(old.count("+% 1") == 1, old)
        program.write_text(old.replace("+% 1", "+% 3"))
        updated = folder / "stride.v"
        save_report(new_report(updated), bench.read_text().replace("expected + 1;", "expected + 3;"))
        cases["stride"] = replay("stride", tb=updated)
        cases["stride"]["original_oracle"] = first_difference("stride", "after 1:")
        program.write_text(old)
    else:
        program = source / "table.hex"
        old = program.read_text()
        require(old.startswith("017\n"), old[:8])
        program.write_text("016\n" + old[4:])
        updated = folder / "bit.v"
        modified = bench.read_text().replace("i * 137 + 23;", "(i * 137 + 23) ^ (i == 0);")
        save_report(new_report(updated), modified)
        cases["bit"] = replay("bit", tb=updated)
        cases["bit"]["original_oracle"] = first_difference("bit", "after 1:")
        fault = decode(folder / "bit/image.bit", pins, name, bench, folder / "reject-storage",
                       reject="RAM word or missing clock at 0", probe=True)
        cases["bit"]["stored_word"] = fault["log"].splitlines()[0]

        program.write_text("000\n" * 2048)
        cleared = folder / "zero.v"
        save_report(new_report(cleared), bench.read_text().replace("i * 137 + 23;", "0;"))
        cases["zero"] = replay("zero", tb=cleared)
        cases["zero"]["original_oracle"] = first_difference("zero", "after 1:")
        program.write_text(old)

        mask = read(pins)
        sites = mask["pins"]
        sites["mask[1]"], sites["mask[0]"] = sites["mask[0]"], sites["mask[1]"]
        save(folder / "mask.json", mask)
        cases["mask"] = replay("mask", selected=folder / "mask.json")
        fault = decode(folder / "mask/image.bit", pins, name, bench, folder / "reject-mask",
                       reject="RAM write mask at 2050", probe=True)
        cases["mask"]["original_oracle"] = fault["log"].splitlines()[0]
        bad = folder / "damaged.bit"
        corrupt = bytearray(original)
        corrupt[4] ^= 1
        with bad.open("xb") as output:
            output.write(corrupt)
        unpacker = Path(os.environ["XUMI_GM_ROOT"]) / "bin/gmunpack"
        error = reference([unpacker, bad, "damaged.txt"], folder, fail=True)
        require("CRC" in error.upper(), error)
        cases["damaged"] = error.strip()

    cases["recovered"] = replay("recovered")
    require((folder / "recovered/image.bit").read_bytes() == original, f"{name}: image did not recover")
    save(folder / "summary.json", cases)


def main():
    xumi, data_root, out = map(Path, sys.argv[1:])
    data = data_root / (PART + "-" + PACKAGE)
    out.mkdir()
    failures = {}
    for name in ("pulse_count", "masked_bank"):
        try:
            run_case(xumi, data, out, name)
        except Exception as error:
            failures[name] = str(error)
            traceback.print_exc()
    save(out / "result.json", dict(failures=failures, board="not_run", implementation="native"))
    require(not failures, failures)


if __name__ == "__main__":
    main()
