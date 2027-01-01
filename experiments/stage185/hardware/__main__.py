"""Run the installed native producer in isolation, then inspect its bytes on the host."""
from argparse import ArgumentParser
import json
from pathlib import Path
import shutil
import subprocess

from experiments.evidence_output import save_report
from experiments.stage72 import require
from experiments.stage133bind.sandbox import libs
from .audit import LANES, audit, decode

HERE = Path(__file__).resolve().parent


def mutate(path, old, new):
    text = path.read_text()
    require(text.count(old) == 1, (path, old))
    path.write_text(text.replace(old, new))


def invoke(prefix, work, name, args, error=None):
    save_report(work / f"{name}.command.json", json.dumps(args) + "\n")
    result = subprocess.run([*prefix, "/xumi", *args], capture_output=True, text=True, timeout=60)
    save_report(work / f"{name}.stderr", result.stderr)
    reason = (work, result.returncode, result.stderr[:1500], result.stdout[:150])
    if error:
        require(result.returncode == 1 and not result.stdout and error in result.stderr, reason)
        require(not any((work / "delivery").iterdir()), "published a rejected implementation")
        return result.stderr.strip()
    require(result.returncode == 0, reason)
    return json.loads(result.stdout)


def exercise(xumi, out):
    results = {}
    runtime = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv", "--tmpfs", "/tmp",
               "--ro-bind", xumi, "/xumi", *libs([xumi])]

    def run(name, opt, *, case="lanes", period=1000, output_min=0, model="full",
            project=False, fast=False, source="cli", locked=False, stale=False,
            extra=(), error=None):
        # Every invocation sees just its own inputs and the executable. Do not
        # mount comparison images, the Python reader, or the repository.
        work = out / name
        inputs = work / "input"
        inputs.mkdir(parents=True)
        delivery = work / "delivery"
        delivery.mkdir()
        top = f"{case}.xum"
        for file in (top, "device.toml", "pins.json"):
            shutil.copyfile(HERE / case / file, inputs / file)
        if period != 1000:
            mutate(inputs / top, "period(1000ps)", f"period({period}ps)")
        if output_min:
            mutate(inputs / top, "output q relative rising(clk) min 0ps",
                   f"output q relative rising(clk) min {output_min}ps")
        device = inputs / "device.toml"
        if model == "gap":
            mutate(device, "q4 = [5, 240]\n", "")
        elif model == "estimate":
            data, sep, _ = device.read_text().partition("[scenarios]\n")
            require(sep, "expected scenario data")
            device.write_text(data.replace(', "scenarios"', ''))
        if project:
            top = "xumi.toml"
            shutil.copyfile(HERE / case / top, inputs / top)
        if locked:
            issue_lock = [*runtime, "--bind", inputs, "/input", "--chdir", "/input"]
            invoke(issue_lock, work, "lock", ["project", top, "--write-lock"])
            if stale:
                mutate(inputs / top, 'opt = "timing-3"', 'opt = "timing-2"')
        prefix = [*runtime, "--ro-bind", inputs, "/input", "--chdir", "/input",
                  "--bind", delivery, "/out"]
        args = ["implement", top, "--device-data", ".", "--pins", "pins.json",
                "--seed", "1", "--out", "/out/bundle"]
        if fast:
            args += ["--config", "fast"]
        if locked:
            args += ["--locked"]
        if opt and source == "cli":
            args += ["--opt", opt]
        response = invoke(prefix, work, "implement", [*args, *extra], error)
        if error:
            results[name] = dict(rejected=error, diagnostic=response)
            return
        bundle = delivery / "bundle"
        for file in ("circuit.json", "layout.json", "image.bit", "report.json"):
            path = bundle / file
            require(path.is_file() and path.stat().st_size and not path.is_symlink(), path)
        require(response == json.loads((bundle / "report.json").read_text()), name)
        results[name] = audit(inputs, bundle, case, opt, source, period, output_min)

    for opt in LANES:
        run(opt, opt)
        run(f"fanout-{opt}", opt, case="fanout")
        run(f"tight-{opt}", opt, period=900)
        run(f"sole-{opt}", opt, period=340)
        run(f"violated-{opt}", opt, period=339, error="E_IMPLEMENT")
    run("hold", "timing-3", output_min=-26)
    run("gap", "timing-3", model="gap")
    run("no-model", "timing-3", model="estimate", error="E_IMPLEMENT")
    run("unverified", None, model="estimate")
    run("recovered", "timing-3")
    for name in ("hold", "gap"):
        require(results[name]["drivers"] == {"q": 7}, results[name])
    require(results["recovered"] == results["timing-3"], "recovery altered hardware")
    run("invalid", "area-4", error="E_IMPLEMENT")
    run("duplicate", "timing-1", extra=("--opt", "area-3"), error="E_IMPLEMENT")

    run("root", "area-2", project=True, source="project")
    run("configured", "timing-3", project=True, fast=True, source="config")
    run("override", "balanced-1", project=True, fast=True)
    run("reverted", "timing-3", project=True, fast=True, source="config")
    run("conflict", "area-2", project=True, fast=True, locked=True, error="E_LOCK")
    run("stale", "timing-2", project=True, fast=True, source="config", locked=True,
        stale=True, error="E_LOCK")
    run("relocked", "timing-3", project=True, fast=True, source="config", locked=True)
    require(results["configured"] == results["reverted"] == results["relocked"], "project revert")
    return results


def faults(out):
    good = (out / "fanout-balanced-2/delivery/bundle/image.bit").read_bytes()
    rejected = {}
    for name, index, mask in (("open", 2, 1), ("truth", 1, 64), ("short", 0, 2)):
        modified = bytearray(good)
        modified[index] ^= mask
        try:
            decode(modified, "qr")
        except ValueError as exc:
            rejected[name] = dict(image=modified.hex(), reason=str(exc))
        else:
            raise ValueError(f"{name}: accepted corrupt image")
    require(decode(good, "qr") == {"q": 1, "r": 2}, "original image")
    return rejected


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    xumi = args.xumi.resolve(strict=True)
    out = args.out.absolute()
    out.mkdir()
    results = exercise(xumi, out)
    report = dict(cases=results, faults=faults(out))
    save_report(out / "report.json", json.dumps(report, indent=2) + "\n")
    print(f"{len(results)} native cases, {len(report['faults'])} detected image faults: {out}")


if __name__ == "__main__":
    main()
