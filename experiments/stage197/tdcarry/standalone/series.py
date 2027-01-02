"""Evaluate public acceptance criteria *after* single-image readback has finished."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdpins.compare import run
from .__main__ import decode, HERE


def compare(images, out):
    # This separate process gets only bytes. No comparison is transmitted
    # to the worker deciding actual routes, register values or truth rows.
    cmd = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
           "--symlink", "usr/lib64", "/lib64", "--chdir", "/tmp",
           "--ro-bind", HERE/"decode.py", "/decode.py",
           "--ro-bind", HERE.parents[1]/"td/frames.py", "/frames.py"]
    for i, path in enumerate(images):
        cmd.extend(["--ro-bind", path, f"/{i}.bit"])
    script = """
import sys, json
from pathlib import Path
sys.path.insert(0, '/')
from decode import payload
raw = [Path(f'/{n}.bit').read_bytes() for n in range(int(sys.argv[1]))]
base = int.from_bytes(payload(raw[0]), 'big')
changes = [(base ^ int.from_bytes(payload(b), 'big')).bit_count() for b in raw]
print(json.dumps(dict(changes=changes, restored=(raw[0]==raw[6]))))
"""
    proc = run([*cmd, "/usr/bin/python3", "-ISB", "-c", script, str(len(images))], out/"changes.log")
    require(proc.returncode == 0, "image differences")
    return json.loads(proc.stdout)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rerouted", action="store_true")
    opts = parser.parse_args()
    root = opts.source.resolve(strict=True)
    device = root/"data/device.toml"
    os.umask(0o077)
    out = opts.out.resolve()
    out.mkdir()
    names = ["base", "zero", "clock", "both", "one", "single", "restore"]
    if opts.rerouted:
        names.append("rst")
    images = [root/n/"delivery/image.bit" for n in names]
    cases = {n: decode(device, image, out/n) for n, image in zip(names, images, strict=True)}
    summary = compare(images, out)
    report = dict(cases=cases, **summary)
    save_report(out/"series.json", json.dumps(report, indent=2)+"\n")
    require(summary["changes"][:7] == [0, 2, 49, 51, 51, 2, 0] and summary["restored"], "changes")
    for i, (name, info) in enumerate(cases.items()):
        key = [3, 0, 0, 0, 1, 1, 3, 3][i]
        moved = 2 <= i <= 4
        require(info["key"] == key and info["terminal"] == 5999999-(3-key)*1024, "terminal "+name)
        require(info["initial"] == (4194305 if i in (3, 4) else 0), "initial "+name)
        require(info["clock"]["same_as_pad"] == (0 if moved else 26), "clock "+name)
        require(info["pad_reset"] == (7 if name == "rst" else 6), "pad reset "+name)
        require((info["sites"], info["receivers"], info["dedicated"], info["direct"]) == (57,164,5,18),
                "inventory "+name)
        require(info["switches"] == 304+int(moved)+int(name=="rst"), "routes "+name)
        require(info["states"] == 16777216 and not info["mismatches"], "behavior "+name)
    decode(device, images[0], out/"faults", faults=True)


if __name__ == "__main__":
    main()
