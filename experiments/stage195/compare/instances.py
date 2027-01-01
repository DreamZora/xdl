"""Compare the placements already checked by the stage 195 image readers."""
import json
import subprocess

from experiments.evidence_output import save_report
from experiments.stage133bind.sandbox import libs
from experiments.stage175.native.verify import require


def verify(diff, root, results, paths, sites, instance, register):
    require(diff["status"] == "ok" and diff["instance"] == instance, ("instance", instance))
    # Check the full inventory, including registers which did not move.
    names = {f"{instance}.{register}[{i}]" for i in range(2)}
    cells = diff["cells"]
    require(len(cells) == len(names) and {c["name"] for c in cells} == names,
            ("selected registers", instance, cells))
    images = []
    for side, key in zip(("before", "after"), paths, strict=True):
        chip = root / key / "chip"
        report = json.loads((chip / "report.json").read_bytes())
        audit = results[key]
        summary = diff[side]
        for field in ("part", "package", "top", "seed", "timing"):
            require(summary[field] == report[field], (key, field, summary[field], report[field]))
        for field in ("resources", "switches"):
            require(summary[field] == audit[field], (key, field, summary[field], audit[field]))
        require(summary["coverage"] == report["timing_analysis"]["coverage"], (key, "coverage"))
        for cell in cells:
            index = audit["register_sites"][cell["name"]]
            placed = cell[side]
            require(placed["kind"] == "dff" and placed["site_id"] == index and placed["site"] == sites[index],
                    (key, cell["name"], placed, index, sites[index]))
        images.append((chip / "image.bit").read_bytes())

    before, after = images
    changed = abs(len(before) - len(after)) + sum(a != b for a, b in zip(before, after))
    require(diff["image"]["changed_bytes"] == changed, (paths, "changed_bytes", changed))


def compare(xumi, data, family, root, results, seeds):
    if family == "model":
        # The pressure model lists 27 pads followed by its 20 register sites.
        sites = {27 + i: f"f{i}" for i in range(20)}
        variant = "timing-3"
    else:
        device = json.loads((data / "device.json").read_bytes())
        sites = {i: site["name"] for i, site in enumerate(device["sites"]) if site["kind"] == "dff"}
        del device
        variant = "hand"

    prefix = ["bwrap", "--unshare-all", "--die-with-parent", "--clearenv", "--tmpfs", "/tmp",
              "--ro-bind", xumi, "/xumi", *libs([xumi]), "--ro-bind", data.resolve(), "/device"]
    pairs = {}
    failures = []
    for top, instance, register in (("toll", "ledger", "earned"), ("alarm", "recorder", "samples")):
        for seed in ((1,) if family == "model" else seeds):
            key = f"{top}-2/{seed}"
            paths = [f"{key}/{name}" for name in ("default", variant)]
            row = pairs[key] = dict(inputs=paths, instance=instance)
            command = [*prefix, "--ro-bind", root / paths[0] / "chip", "/before",
                       "--ro-bind", root / paths[1] / "chip", "/after", "--chdir", "/tmp",
                       "/xumi", "device", "diff", "/device", "/before", "/after", "--instance"]
            try:
                if seed == 1:
                    short = instance[:-1]
                    bad = subprocess.run([*command, short], capture_output=True, text=True, timeout=240)
                    row["rejected_prefix"] = bad.stderr.strip()
                    require(bad.returncode == 1 and not bad.stdout and short in bad.stderr,
                            ("prefix", short, bad.returncode, bad.stderr[-1000:]))
                result = subprocess.run([*command, instance], capture_output=True, text=True, timeout=240)
                require(result.returncode == 0, (key, result.returncode, result.stderr[-1000:]))
                row["diff"] = json.loads(result.stdout)
                verify(row["diff"], root, results, paths, sites, instance, register)
            except Exception as error:
                row["failure"] = str(error)[:1000]
                failures.append(key)
    report = dict(family=family, pairs=pairs, failures=failures)
    save_report(root / "compare.json", json.dumps(report, indent=2) + "\n")
    require(not failures, ("device diff", {key: pairs[key]["failure"] for key in failures}))
    print(f"device diff: {len(pairs)} {family} pairs, two rejected prefixes", flush=True)
