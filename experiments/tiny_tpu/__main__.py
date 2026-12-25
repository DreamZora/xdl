"""Run the exact upstream tests and an independently scheduled pin-level trace."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from xml.etree import ElementTree

from .oracle import SEED, cases, multiply, pack, trace, unpack

REVISION = "910063ac2019e1ac8646d64ad176afd2c22a5d91"
RTL = ["pe.sv", "systolic_array.sv", "controller.sv", "tiny_tpu_top.sv"]
HERE = Path(__file__).resolve().parent
SUITES = {
    "golden": ["test_golden_basic", "test_expected_cycles", "test_expected_result_cycles",
               "test_shape_mismatch", "test_to_q"],
    "pe": ["pe_basic", "pe_random"],
    "systolic_array": ["weight_mapping_check", "wiring_basic", "single_row_path"],
    "top": ["matmul_random_20", "cycle_count_matches", "result_ready_cycle"],
}


def run(cwd: Path, *cmd, env=None) -> str:
    result = subprocess.run(cmd, cwd=cwd, env=env, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=300)
    if result.returncode:
        raise RuntimeError(f"{cmd} exited {result.returncode}\n{result.stdout[-4096:]}")
    return result.stdout.strip()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(upstream: Path, root: Path) -> dict:
    head = run(upstream, "git", "rev-parse", "HEAD")
    if head != REVISION:
        raise ValueError(f"expected tiny-tpu {REVISION}, found {head}")
    # Read committed blobs only. Do not run a simulation in the checkout.
    files = ["LICENSE", ".github/workflows/rtl.yml", *("rtl/" + rtl for rtl in RTL),
             "sim/Makefile", "sim/conftest.py", "sim/golden.py",
             *("sim/test_" + name + ".py" for name in SUITES if name != "golden")]
    for file in files:
        path = root / file
        path.parent.mkdir(parents=True, exist_ok=True)
        data = subprocess.check_output(["git", "--no-replace-objects", "show",
                                        f"{REVISION}:{file}"], cwd=upstream, timeout=15)
        path.write_bytes(data)
    return {file: digest(root / file) for file in files}


def validate_xml(path: Path, name: str) -> list[str]:
    tests = ElementTree.parse(path).findall(".//testcase")
    names = sorted(test.attrib["name"] for test in tests)
    if names != sorted(SUITES[name]) or any(
        node.tag in {"failure", "error", "skipped"} for test in tests for node in test
    ):
        raise ValueError(f"missing, extra, failed or skipped tests in {name}: {names}")
    return names


def upstream_ci(root: Path) -> dict:
    env = dict(os.environ, COCOTB_RANDOM_SEED=str(SEED), SIM="verilator")
    run(root, "verilator", "--lint-only", "-Wall", *("rtl/" + name for name in RTL))
    run(root, sys.executable, "-m", "pytest", "sim/golden.py", "-q",
        "--junitxml=golden.xml", env=env)
    status = {"golden": validate_xml(root / "golden.xml", "golden")}
    for suite, module, count in (("pe", "pe", 1), ("systolic_array", "systolic_array", 2),
                                 ("top", "tiny_tpu_top", 4)):
        sources = " ".join("../rtl/" + file for file in RTL[:count])
        run(root / "sim", "make", "-j3", "SIM=verilator", "WAVES=0",
            f"MODULE=test_{suite}", f"TOPLEVEL={module}", f"SIM_BUILD=sim_build/{module}",
            f"VERILOG_SOURCES={sources}", f"COCOTB_RESULTS_FILE={suite}.xml", env=env)
        status[suite] = validate_xml(root / "sim" / f"{suite}.xml", suite)
    return status


def compare_golden(root: Path) -> dict:
    """Cross-check the exact same A/B pairs against the upstream NumPy function."""
    import numpy as np

    golden = runpy.run_path(str(root / "sim" / "golden.py"))["matmul_golden"]
    checked = []
    for name, a, b, _ in cases():
        matrices = (np.array(data, dtype=np.int8).reshape(4, 4) for data in (a, b))
        values = golden(*matrices).ravel().tolist()
        if tuple(values) != multiply(a, b):
            raise AssertionError(f"{name}: upstream golden differs from integer model")
        checked.append((name, values))
    return {"pairs": len(checked), "sha256": hashlib.sha256(json.dumps(checked).encode()).hexdigest()}


def compare(samples, lines):
    expected = ((t, phase, sample) for t, sample in enumerate(samples)
                for phase in (("edge",) if sample.rst_n else ("reset", "edge")))
    first = None
    for (t, phase, sample), row in zip(expected, lines, strict=True):
        label, event, done, matrix = row.split()
        if ((int(label), event) != (t, phase) or done not in ("0", "1")
                or len(matrix) != 128 or set(matrix.lower()) - set("0123456789abcdef")):
            raise ValueError(f"bad observation at {t} {phase}: {row}")
        actual = unpack(int(matrix, 16), 32)
        try:
            sample.check(int(done), actual)
        except AssertionError as error:
            if first is None:
                first = str(error)
    return first


def replay(root: Path) -> dict:
    samples = list(trace())
    inputs = root / "stimulus.txt"
    inputs.write_text("".join(
        f"{s.rst_n} {s.start} {pack(s.a, 8):032x} {pack(s.b, 8):032x}\n" for s in samples))
    run(root, "verilator", "--binary", "--timing", "-j", "3", "--top-module", "replay",
        *("rtl/" + name for name in RTL), HERE / "flat.sv", HERE / "replay.v")
    trials = {}
    for mode, expected in (("clean", None),
                           ("bad_sign", "negate t=9 C[0][0] expected=-1 actual=127"),
                           ("late_last", "negate t=15 C[3][3] expected=-16 actual=0")):
        output = root / "trace.txt"
        output.unlink(missing_ok=True)
        run(root, "obj_dir/Vreplay", f"+count={len(samples)}", "+" + mode)
        lines = output.read_text().splitlines()
        first = compare(samples, lines)
        if first != expected:
            raise AssertionError(f"{mode}: expected first error {expected}, got {first}")
        trials[mode] = {"first_error": first, "sha256": digest(output), "samples": len(lines)}
    return {"stimulus_sha256": digest(inputs), "cycles": len(samples),
            "starts": sum(s.start for s in samples), "trials": trials}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path, help="local tinycomputers/tiny-tpu checkout")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="tiny-tpu-") as work:
        root = Path(work)
        report = {
            "revision": REVISION, "source": "https://github.com/tinycomputers/tiny-tpu",
            "license": "MIT", "upstream_sha256": snapshot(args.upstream, root),
            "runner_sha256": {p: digest(HERE / p) for p in
                              ("__main__.py", "oracle.py", "flat.sv", "replay.v")},
            "seed": SEED, "upstream_matrix_seed": 42, "N": 4, "DATA_W": 8, "ACC_W": 32,
            "python": sys.version.split()[0], "cocotb": run(root, "cocotb-config", "--version"),
            "numpy": run(root, sys.executable, "-c", "import numpy; print(numpy.__version__)"),
            "pytest": run(root, sys.executable, "-m", "pytest", "--version"),
            "verilator": run(root, "verilator", "--version"),
            "compiler": run(root, "g++", "--version").splitlines()[0],
            "upstream_passed": upstream_ci(root), "golden": compare_golden(root),
            "replay": replay(root),
        }
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.json:
        args.json.write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
