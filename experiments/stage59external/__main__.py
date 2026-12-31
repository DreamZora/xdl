"""Exercise the locked external mapping task, then route its unmodified JSON."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess
import sys

from xumi_tools.coverage import require
from ..stage59source.__main__ import MODEL, ROWS, SOURCE, check_device, digest, pinned, read, vectors

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PACKAGE = ROOT / "extensions/ice40/product"
PACKED = HERE.parent / "stage59packed/Product.xum"


def invoke(args, error=None):
    proc = subprocess.run(args, capture_output=True, text=True, timeout=120)
    if error:
        require(proc.returncode != 0 and not proc.stdout and error in proc.stderr, proc.stderr)
        return
    require(proc.returncode == 0, proc.stderr)
    return json.loads(proc.stdout)


def exercise(args, prefix, model, codes, data, name, source, mode, stages):
    case = f"{name}-{mode}-{stages}"
    folder = args.out / case
    work = folder / "device"
    work.mkdir(parents=True)
    path = folder / "delivery"
    cmd = [*prefix, "--run", "ice40.product:external", "--", source,
           "--compiler", args.compiler, "-P", f"MODE={mode}", "-P", f"STAGES={stages}", "--out", path]
    result = invoke(cmd)
    require(result == invoke([*cmd, "--check"]), "mapping is not reproducible")
    require(result["cells"] == {"SB_DFF": 16 * stages, "SB_DFFSR": 32, "SB_MAC16": 1}
            and result["timing"] == result["functional_replay"] == "not_run", "unexpected map")
    paths = {Path(p).name for p in result["dependencies"]}
    require({"mul2dsp.v", "dsp_map.v"} <= paths, "missing multiplier maps")
    signed = mode == 2
    rows = list(vectors(signed, stages))
    require(len(rows) == ROWS, "missing stimulus")
    (folder / "vectors.hex").write_text("".join(rows))
    shutil.copyfile(path / "mapped.json", work / "net.json")
    device = check_device(work, args.patched, model, signed, stages, codes, data)
    require(device["timing"]["data_setup"] == "met", case)
    if name == "explicit":
        original = json.loads((HERE.parent / "stage59source/results.json").read_bytes())
        reference, = (r["device"] for r in original["cases"] if r["mode"] == mode and r["stages"] == stages)
        require(device == reference, f"changed explicit implementation: {case}")
    require(digest(work / "net.json") == result["artifacts"]["mapped.json"], "mapping changed")
    if name == "packed" and (mode, stages) == (1, 2):
        (path / "mapped.json").write_text("{}")
        invoke([*cmd, "--check"], "different file: mapped.json")
        shutil.copyfile(work / "net.json", path / "mapped.json")
    return case, dict(device=device, script=result["script"], source=digest(source))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "out", "patched", "icestorm"):
        cli.add_argument("--" + key, type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True)
    args.patched = args.patched.resolve(strict=True)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    lock = args.out / "product.lock"
    subprocess.run([args.compiler, "--extension", PACKAGE, "--emit", "extension-lock", "-o", lock], check=True)
    prefix = [sys.executable, "-m", "xumi_tools", "extensions", "--extension", PACKAGE, "--locked", lock]
    model = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve() / "share/yosys/ice40/cells_sim.v"
    pinned(model, MODEL)
    codes, data = read(args.icestorm.resolve(strict=True))
    for task, src, opts, failure in [
        ("map", SOURCE, [], "yosys failed (SIGSEGV)"),
        ("map", PACKED, [], "product expected 1 SB_MAC16, found 0"),
        ("external", SOURCE, ["--logic"], "external requires a hard multiplier"),
    ]:
        bad = args.out / "bad"
        invoke([*prefix, "--run", f"ice40.product:{task}", "--", src, "--compiler", args.compiler,
                *opts, "--out", bad], failure)
        require(not bad.exists(), "failed synthesis left a delivery")
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = [pool.submit(exercise, args, prefix, model, codes, data, name, src, mode, stages)
                 for name, src in (("explicit", SOURCE), ("packed", PACKED))
                 for mode in (1, 2) for stages in (2, 3)]
        cases = dict(task.result() for task in tasks)
    report = dict(cases=cases, package=json.loads(lock.read_bytes())["packages"]["ice40.product"]["files"],
                  compiler=digest(args.compiler), patched=digest(args.patched), model=MODEL,
                  yosys=digest(Path(shutil.which("yosys"))))
    (args.out / "results.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    if args.compare:
        prior = json.loads((HERE / "results.json").read_bytes())
        require(dict(prior, compiler=report["compiler"], patched=report["patched"]) == report, "changed result")
    for name, case in cases.items():
        print(name, case["device"]["timing"]["slack_ps"], "ps")


if __name__ == "__main__":
    main()
