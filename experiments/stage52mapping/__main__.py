"""Rebuild the 52m target selection trials and simulate the emitted netlists."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from xumi_tools.project.manifest import digest, encoded
from ..stage33b.__main__ import run
from ..stage36a.audit import elaborated, memory
from ..stage39b.shared import prepare, check, require
from ..stage46h.device import vectors


HERE = Path(__file__).resolve().parent
MULT = HERE.parent/"stage51timing"


def invoke(work, *args, failure=None):
    cmd = [sys.executable, "-m", "xumi_tools.mapping", *args]
    proc = subprocess.run(cmd, cwd=work, env=dict(os.environ, PYTHONPATH=str(HERE.parents[1])),
                          timeout=240, capture_output=True, text=True)
    if failure:
        require(proc.returncode == 1 and failure in proc.stderr and not proc.stdout,
                (failure, proc.returncode, proc.stderr[-600:]))
        return proc.stderr.strip()
    require(proc.returncode == 0, proc.stderr)
    return json.loads(proc.stdout)


def command(work, exe, name, kind):
    source = "Ram.xum" if kind == "ram" else "Product.xum"
    profile = "hx1k.toml" if kind == "ram" else "up5k.toml"
    shutil.copyfile(HERE/profile, work/profile)
    params = ["--image", "DATA=data.hex"] if kind == "ram" else []
    return [source, *params, "--compiler", exe, "--target", profile, "--out", name]


def portable_digests(out, report):
    """Only normalize Yosys's installation prefix in the cross-machine summary."""
    root = Path(shutil.which("yosys")).resolve().parent/"../share/yosys"
    data = (out/"mapped.json").read_bytes()
    for path in (root, root.resolve()):
        data = data.replace(str(path).encode()+b"/", b"@YOSYS@/")
    result = dict(report["artifacts"])
    del result["mapped.json"]
    result["mapped.json@YOSYS"] = sha256(data).hexdigest()
    return result


def trial(work, exe, model, op, hard):
    work.mkdir()
    ram = op == "ram"
    kind = "ram" if ram else "product"
    if ram:
        prepare(work, 256, manual=True)
    else:
        (work/"Product.xum").write_text((MULT/"Product.xum").read_text().replace("umul(", op+"("))
        (work/"expected.hex").write_text(vectors(op == "smul"))
        shutil.copyfile(MULT/"bench.sv", work/"bench.sv")
    cmd = command(work, exe, "build", kind) + (["--require", kind] if hard else ["--logic"])
    report = invoke(work, *cmd)
    out = work/"build"
    require(report == invoke(work, *cmd, "--check") == json.loads((out/"report.json").read_bytes()),
            "fresh build did not reproduce the delivery")
    for path, expected in report["artifacts"].items():
        require(digest(out/path) == expected, path)
    fmt = "rtlil" if hard else "gates"
    cli = run(work, exe, *cmd[:cmd.index("--compiler")], "--emit", fmt)
    require(report["backend"] == fmt and (out/"design.il").read_text() == cli,
            "changed Xumi output")
    counts = report["cells"]
    primitive = "SB_RAM40_4K" if ram else "SB_MAC16"
    require(counts.get(primitive, 0) == int(hard), f"lost {kind} or wrong control")
    if hard:
        block, = report["matches"][kind].values()
        require(block["live_bits"] == 16, "not all bits used")
    if ram and hard:
        net = json.loads((out/"mapped.json").read_bytes())["modules"]["Ram"]
        memory(net["cells"], primitive, False)
    bench = "tb" if ram else "bench"
    run(work, "iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", bench,
        "-o", "sim", model, "build/mapped.v", "bench.sv")
    instances = elaborated(work/"sim")
    if not ram:
        require(instances.pop("bench") == instances.pop("Product") == 1, "wrong top")
    require(instances == counts, "elaborated cells differ from JSON")
    trace = run(work, "vvp", "sim")
    if ram:
        replay = check(trace, 256)
    else:
        require(trace.strip() == "PASS 65536", "wrong product")
        replay = dict(pairs=65536)
    return dict(backend=fmt, cells=counts, matches=report["matches"], replay=replay,
                artifacts=portable_digests(out, report), inputs=report["image_sha256"],
                profile=report["profile_sha256"], bench=digest(work/"bench.sv"),
                stimulus=digest(work/("stimulus.txt" if ram else "expected.hex")))


def failures(work, exe):
    results = {}
    for key, flag, error in [("umul", "", "product expected 1 SB_MAC16, found 0"),
                             ("ram", '"-nobram"', "ram expected 1 SB_RAM40_4K, found 0")]:
        d = work/(key+"-hard")
        kind = "ram" if key == "ram" else "product"
        cmd = command(d, exe, "reject", kind) + ["--require", kind]
        profile = d/cmd[cmd.index("--target")+1]
        text = profile.read_text()
        profile.write_text(text.replace('options = ["-dsp"]' if key == "umul" else 'options = []',
                                        f'options = [{flag}]'))
        results[key] = invoke(d, *cmd, failure=error)
        require(not (d/"reject").exists(), "failed request published a delivery")
        profile.write_text(text)
        cmd[cmd.index("--out")+1] = "build"
        for path, expected in [(d/"build/mapped.json", "different file: mapped.json"),
                               (d/"build/design.il", "different file: design.il"),
                               (d/"build/report.json", "different file: report.json"),
                               (profile, "different file: report.json")]:
            raw = path.read_bytes()
            path.write_bytes(raw+b" ")
            results[key+"/"+path.name] = invoke(d, *cmd, "--check", failure=expected)
            require(path.read_bytes() == raw+b" ", "check overwrote stale output")
            path.write_bytes(raw)
        if key == "ram":
            image = d/"data.hex"
            old = image.read_bytes()
            image.write_bytes(b"0000"+old[4:])
            results["image"] = invoke(d, *cmd, "--check", failure="different file: design.il")
            image.write_bytes(old)
        invoke(d, *cmd, "--check")
    d = work/"umul-hard"
    cmd = command(d, exe, "reject", "product")
    results["target"] = invoke(d, *cmd, "--require", "ram", failure="lacks capability ram")
    for fault, expr, error in (("width", "umul(slice(x,6,0),y) +& 0", "unsupported product"),
                               ("absent", "cat(x,y)", "no product in Xumi")):
        source = d/"Product.xum"
        old = source.read_text()
        source.write_text(old.replace("umul(x, y)", expr))
        results[fault] = invoke(d, *cmd, "--require", "product", failure=error)
        source.write_text(old)
    require(not (d/"reject").exists(), "partial delivery after failure")
    return results


def run_all(work, compiler, model):
    known = json.loads((HERE.parent/"stage50hw/device-optimized.json").read_bytes())["hashes"]
    require(digest(model) == known["model"], "wrong cell model")
    result = {"compiler": digest(compiler), "model": digest(model), "cases": {}}
    for op in ("umul", "smul", "ram"):
        for hard in (True, False):
            name = op+("-hard" if hard else "-logic")
            result["cases"][name] = trial(work/name, compiler, model, op, hard)
    result["rejections"] = failures(work, compiler)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("--model", type=Path)
    cli.add_argument("--out", type=Path, help="new directory to retain all deliveries")
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    model = (args.model or Path(shutil.which("yosys")).resolve().parents[1]/
             "share/yosys/ice40/cells_sim.v").resolve(strict=True)
    exe = args.compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        if args.out:
            args.out.mkdir(parents=True)
        result = run_all(args.out.resolve() if args.out else Path(tmp), exe, model)
    if args.compare:
        old = json.loads((HERE/"results.json").read_bytes())
        old["compiler"] = result["compiler"]
        require(old == result, "mapping results differ")
    print(encoded(result).decode(), end="")


if __name__ == "__main__":
    main()
