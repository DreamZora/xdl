"""Check generated instances with the same explicit target task as stages 59d."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from xumi_tools.coverage import require
from ..stage53db.__main__ import FLAGS, MODEL
from ..stage53db.library import parameters, pinned, read
from ..stage59dsp import external
from ..stage59dsp.replay import simulate, unpack
from ..stage59external.__main__ import PACKAGE, invoke
from ..syntax.verify_rtl import run
from .__main__ import FORMS, HERE, ROWS, digest, vectors


def normalize_sdf(text, cells):
    """Require every routed instance exactly once, including all escaping."""
    def escape(key):
        return re.sub(r"([$\[\]])", r"\\\1", key)

    names = re.findall(r"\(INSTANCE ([^()\s]+)\)", text)
    expected = {escape(key): key for key in cells}
    require(len(names) == len(expected) == len(cells) and set(names) == set(expected),
            "SDF names differ from placed cells")
    for start, end in re.findall(r"\(INTERCONNECT (\S+) (\S+)", text):
        for pin in (start, end):
            name, _, port = pin.rpartition("/")
            require(name in expected and port in cells[expected[name]]["connections"], "SDF endpoint")
    resolved = re.sub(r"\\([$\[\]])", r"\1", text)
    require("\\" not in resolved, "unsupported SDF escape")
    return resolved


def trial(args, prefix, model, codes, tables, mode, n):
    folder = args.out / f"m{mode}s{n}"
    path = folder / "delivery"
    work = folder / "device"
    work.mkdir(parents=True)
    main, child = FORMS["generated"]
    cmd = [*prefix, "--run", "ice40.product:external", "--", main, "--lib", child, "--compiler", args.compiler,
           "-P", f"MODE={mode}", "-P", f"STAGES={n}", "--out", path]
    result = invoke(cmd)
    require(result == invoke([*cmd, "--check"]), "unstable mapping")
    require(result["cells"] == {"SB_DFF": 16*n, "SB_DFFSR": 32, "SB_MAC16": 1, "$scopeinfo": n}
            and result["functional_replay"] == result["timing"] == "not_run", "unexpected map")
    signed = mode == 2
    (folder / "vectors.hex").write_text("".join(vectors(signed, n)))
    shutil.copyfile(path / "mapped.json", work / "net.json")
    mapped = json.loads((work / "net.json").read_bytes())["modules"]["Product"]

    # $scopeinfo cells describe hierarchy, with no pins. Exclude only from
    # the expected count of Verilog instances. Both tools read the original JSON.
    metadata = {k for k, c in mapped["cells"].items() if c["type"] == "$scopeinfo"}
    require(metadata == {f"delay$gen${i}" for i in range(n)}, "unidentified scope metadata")
    for name in metadata:
        cell = mapped["cells"][name]
        require(not cell["connections"] and not cell["port_directions"]
                and cell["attributes"]["module"] == "Stage$W$16", f"bad scope {name}")
    expected = {k: c for k, c in mapped["cells"].items() if k not in metadata}
    before = simulate(work, model, dict(mapped, cells=expected), False, ROWS)
    log = run(work, args.patched, *FLAGS, "--json", "net.json", timeout=90)
    (work / "route.log").write_text(log)
    require(digest(work / "net.json") == result["artifacts"]["mapped.json"], "changed input")
    route = json.loads((work / "routed.json").read_bytes())
    top = route["modules"]["top"]
    key = "SB_MAC16_MUL_" + ("S" if signed else "U") + "_16X16_BYPASS"
    analysis = work / "analysis"
    analysis.mkdir()
    for name in ("routed.json", "report.json"):
        shutil.copyfile(work / name, analysis / name)
    resolved = normalize_sdf((work / "timing.sdf").read_text(), top["cells"])
    (analysis / "timing.sdf").write_text(resolved)
    timing = external.check(analysis, parameters(codes[key]), tables[key], n)
    unpack(top, mapped, signed, False)
    (work / "adapted.json").write_text(json.dumps(route, sort_keys=True))
    after = simulate(work, model, top, True, ROWS)
    hashes = {f: digest(work / f) for f in ("analysis/checks.json", "analysis/timing.sdf", "test.asc", "timing.sdf")}
    print(mode, n, timing["data_setup"], timing["slack_ps"], "ps", flush=True)
    return dict(mode=mode, stages=n, template=key, timing=timing, mapped=before, routed=after,
                hashes=hashes, script=result["script"], scopes=sorted(metadata))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    for key in ("patched", "icestorm", "out"):
        cli.add_argument("--" + key, type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True)
    args.patched = args.patched.resolve(strict=True)
    lock = args.out / "product.lock"
    subprocess.run([args.compiler, "--extension", PACKAGE, "--emit", "extension-lock", "-o", lock], check=True)
    prefix = [sys.executable, "-m", "xumi_tools", "extensions", "--extension", PACKAGE, "--locked", lock]
    model = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve() / "share/yosys/ice40/cells_sim.v"
    pinned(model, MODEL)
    codes, tables = read(args.icestorm.resolve(strict=True))
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(trial, args, prefix, model, codes, tables, mode, n)
                for mode in (1, 2) for n in (2, 3)]
        cases = [job.result() for job in jobs]
    tools = {k: digest(Path(shutil.which(k))) for k in ("iverilog", "vvp", "yosys", "yosys-abc")}
    tools.update(model=MODEL, compiler=digest(args.compiler), patched=digest(args.patched))
    report = dict(cases=cases, tools=tools, sources=[digest(f) for f in FORMS["generated"]],
                  package=json.loads(lock.read_bytes())["packages"]["ice40.product"]["files"])
    (args.out / "device.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    if args.compare:
        prior = json.loads((HERE / "device.json").read_bytes())
        for name in ("compiler", "patched"):
            prior["tools"][name] = tools[name]
        require(prior == report, "device evidence changed")


if __name__ == "__main__":
    main()
