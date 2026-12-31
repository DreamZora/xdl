"""Host-only acceptance of the native UP5K product package."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess

from experiments.stage53db.audit import verify
from experiments.stage53db.library import parameters, read
from experiments.stage59dsp.replay import BENCH, vectors

ROOT = Path(__file__).resolve().parents[3]


def checked(cmd, *, error=None, cwd=None):
    process = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, timeout=180)
    if error:
        if process.returncode == 0 or error not in process.stderr:
            raise AssertionError(f"expected {error}: {process.stderr}")
    elif process.returncode:
        raise AssertionError(f"{cmd}: {process.stderr}")
    return process.stdout


def replay(folder, tools, signed, stages):
    """Compare the delivered mapped.v with a separate arithmetic history."""
    model = Path(tools["yosys"]).parent.parent / "share/yosys/ice40/cells_sim.v"
    rows = list(vectors(signed, stages))
    (folder / "vectors.hex").write_text("".join(rows))
    sim = folder / "simulation"
    sim.mkdir()
    checked([tools["iverilog"], "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS",
             "-s", "bench", f"-Pbench.ROWS={len(rows)}", "-o", "sim", model,
             folder / "map/mapped.v", BENCH], cwd=sim)
    result = checked([tools["vvp"], "sim"], cwd=sim)
    if result.strip() != "PASS 65567 196702":
        raise AssertionError(result)
    return result.strip()


def run(xumi, work, tools, icestorm):
    """xumi can include an isolation prefix. Only work and native dependencies are needed inside."""
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    package = work / "product package"
    shutil.copytree(ROOT / "extensions/ice40/product_native", package)
    source = work / "Product.xum"
    shutil.copyfile(ROOT / "experiments/stage51timing/Product.xum", source)
    lock = work / "product.lock"
    base = [*xumi, "extensions", "--extension", package]
    checked([*base, "--write-lock", lock])
    base += ["--locked", lock, "--trust", "--tool", f"yosys={tools['yosys']}"]
    abc = ["--tool", f"abc={tools['abc']}"]
    router = ["--tool", f"nextpnr={tools['nextpnr']}"]
    codes, data = read(Path(icestorm))

    def route(folder, sign, width=16):
        key = f"SB_MAC16_MUL_{sign}_{width}X{width}_BYPASS"
        return verify(folder, data[key], parameters(codes[key]))

    delivery = work / "single"
    checked([*base, "--run", "ice40.product:map", *abc, "--input", f"source={source}",
             "--out", delivery])
    mapped = delivery / "map/mapped.json"
    net = json.loads(mapped.read_bytes())
    cells = net["modules"]["Product"]["cells"].values()
    dsp, = [cell for cell in cells if cell["type"] == "SB_MAC16"]
    dsp["parameters"]["A_SIGNED"] = "1".zfill(32)
    mixed = work / "mixed.json"
    mixed.write_text(json.dumps(net))
    place = [*base, *router, "--out", work / "routed"]
    checked([*place, "--run", "ice40.product:place", "--input", f"netlist={mixed}"],
            error="A_SIGNED")
    if (work / "routed").exists():
        raise AssertionError("rejected route left a delivery")
    task = checked([*place, "--run", "iceproduct", "--input", f"netlist={mapped}",
                    "--param", "seed=41"])
    if json.loads(task)["task"] != "ice40.product:place":
        raise AssertionError("alias selected a different task")
    result = {"unsigned": route(work / "routed", "U")}
    checked([*base, "--run", "ice40.product:build", *abc, *router, "--out", work / "tool"])
    result["signed"] = route(work / "tool", "S")

    timing = work / "timings_up5k.txt"
    shutil.copyfile(Path(icestorm) / "icefuzz" / timing.name, timing)
    projects = {}
    for layout, stage, width in [("cluster", "stage54dsp", 16), ("dual", "stage53dsp", 8)]:
        target = work / f"{layout}.toml"
        projects[layout] = target
        shutil.copyfile(ROOT / f"experiments/{stage}/product.toml", target)
        out = work / layout
        cmd = [*base, *router, "--run", "iceproduct", "--input", f"netlist={mapped}",
               "--input", f"target={target}", "--input", f"timing={timing}",
               "--param", f"layout={layout}", "--out", out]
        checked(cmd)
        audit = route(out, "U", width)
        setup = json.loads((out / "setup.json").read_bytes())
        if (setup["slack_ps"] != 20000 - audit["ceil_ps"]
                or setup["pin_pairs"] != audit["paths"]
                or setup["critical"]["truncated_ps"] != audit["period_ps"]):
            raise AssertionError((setup, audit))
        result[layout] = {"slack_ps": setup["slack_ps"], "paths": audit["paths"]}
    paths = work / "dual/paths.json"
    saved = paths.read_bytes()
    paths.write_text("[]")
    checked([*cmd, "--check"], error="E_STALE_TASK")
    paths.write_bytes(saved)
    if not json.loads(checked([*cmd, "--check"]))["verified"]:
        raise AssertionError("rebuild failed")

    # A measured setup failure has an actionable report. Invalid projects
    # (missing table or a signed clock over the device limit) never route.
    direct = [*xumi, "placement", mapped, "--profile", package / "placement.toml",
              "--nextpnr", tools["nextpnr"], "--seed", "41", "--layout", "dual"]
    target = work / "fast.toml"
    target.write_text(projects["dual"].read_text().replace("20000", "12000"))
    checked([*direct, "--target", target, "--out", work / "fast"], error="pinned timing")
    checked([*direct, "--target", target, "--timing", timing, "--out", work / "fast"],
            error="E_SETUP")
    violation = json.loads((work / "fast/setup.json").read_bytes())
    if violation["slack_ps"] != 12000 - audit["ceil_ps"]:
        raise AssertionError(violation)
    result["violation_ps"] = violation["slack_ps"]
    target.write_text(projects["cluster"].read_text().replace("20000", "19999")
                      .replace('top = "Product"', 'top = "probe"'))
    checked([*xumi, "placement", work / "tool/map/mapped.json", *direct[len(xumi) + 2:],
             "--target", target, "--timing", timing, "--out", work / "overclock"],
            error="limited to 50 MHz")

    for name, src, mode, stages in [
        ("explicit", "examples/stage59/Product.xum", 2, 3),
        ("packed", "experiments/stage59packed/Product.xum", 1, 2),
    ]:
        design = work / f"{name}.xum"
        shutil.copyfile(ROOT / src, design)
        out = work / name
        checked([*base, "--run", "ice40.product:external", *abc, "--input", f"source={design}",
                 "-P", f"MODE={mode}", "-P", f"STAGES={stages}", "--out", out])
        report = json.loads((out / "map/report.json").read_bytes())
        if report["cells"] != {"SB_DFF": 16 * stages, "SB_DFFSR": 32, "SB_MAC16": 1}:
            raise AssertionError(report["cells"])
        result[name] = {"cells": report["cells"], "replay": replay(out, tools, mode == 2, stages)}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    paths = ["xumi", "icestorm", "yosys", "abc", "nextpnr", "iverilog", "vvp"]
    for arg in [*paths, "work"]:
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    selected = {name: getattr(args, name).absolute() for name in paths[2:]}
    print(json.dumps(run([args.xumi], args.work, selected, args.icestorm), indent=2))
