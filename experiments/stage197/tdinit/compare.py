"""Offline, same-host comparison of one emitted memory record with the TD controls."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess

REVISION = "e582e1aedce6f45e2054b51ec5a4b85f7c1ab28b05b8d1b2e9485e5b722cd43c"
ENABLED = "4c71811fc5240db55c70f1efae7a2d4a03fca59db96cd8dd5d351258d2973deb"
CASES = ("sparse", "dense", "zero", *(f"bit{i:02}" for i in range(14)), "restore")


def verify_ports(folder):
    """All input, address and result bits must be direct connections."""
    from readback import check
    cells = json.loads((folder / "circuit.json").read_bytes())["cells"]
    ram, = [c for c in cells if c["kind"] not in ("input", "output", "clock")]
    check(len(cells) == 49 and ram["kind"] == "ram_hold_512x18:we-high:mask-none", "native storage")
    pins = {c["name"]: c["outputs"]["O"] for c in cells if c["kind"] in ("input", "clock")}
    check(len(set(pins.values())) == 30, "aliased input")
    inputs = {"CLK": pins["clk"], "EN": pins["en"], "WE": pins["we"]}
    for role, port, width in (("D", "data", 18), ("A", "addr", 9)):
        inputs.update({f"{role}{i}": pins[f"{port}[{i}]"] for i in range(width)})
    outputs = {c["name"]: c["inputs"]["I"] for c in cells if c["kind"] == "output"}
    check(ram["inputs"] == inputs, "native memory inputs")
    check(ram["outputs"] == {f"Q{i}": outputs[f"value[{i}]"] for i in range(18)}, "native outputs")
    report = json.loads((folder / "report.json").read_bytes())
    check(report["switches"] == 0 and report["board"] == "not_run", "unexpected routing")


def compare(revision):
    from readback import START, BLOCK, check, image, expected, compare as check_words

    def packet(case):
        folder = "planes" if case.startswith("bit") else "samples"
        raw = (Path("/") / folder / case / "td/design.bit").read_bytes()
        data, _ = image(raw, case != "none")
        if case == "none":
            check(data is None, "absent block")
            return None
        check_words(data, expected(case))
        body = raw.partition(b"\n\n")[2]
        return body[START:START+BLOCK]

    def difference(a, b):
        return next((i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y), None)

    compared = {}
    controls = {case: packet(case) for case in CASES}
    for case in CASES:
        folder = Path("/native") / case / "delivery"
        if revision == ENABLED:
            verify_ports(folder)
        candidate = (folder / "image.bit").read_bytes()
        check(len(candidate) == BLOCK, case + ".size")
        first = difference(controls[case], candidate)
        check(first is None, f"{case}: first mismatch at byte {first}")
        compared[case] = len(candidate)
    wrong = difference(controls["zero"], Path("/native/sparse/delivery/image.bit").read_bytes())
    check(wrong == 7, "wrong data not detected at the expected byte")
    check(controls["sparse"] == controls["restore"], "restore")
    check(packet("none") is None, "unexpected data in NONE")
    report = dict(revision=revision, matched=compared, bytes=sum(compared.values()),
                  first_bad_byte=wrong, restored=True, td_absent=True)
    if revision == ENABLED:
        report["independent_controls"] = dict(inputs=30, outputs=18, banks=1, luts=0)
    return report


def main():
    from ...evidence_output import save_report
    from ...stage133bind.sandbox import libs
    from ..td.__main__ import BOX
    from .readback import expected

    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--enabled", action="store_true", help="use separate enable and write pins")
    for name in ("samples", "planes", "kit", "out"):
        cli.add_argument("--" + name, type=Path, required=True)
    args = cli.parse_args()
    revision = ENABLED if args.enabled else REVISION
    if (args.kit / "revision.txt").read_text().strip() != revision:
        cli.error("expected pir-linux-x86_64 at " + revision)
    os.umask(0o077)
    args.out.mkdir()
    exe = (args.kit / "xumi").resolve(strict=True)
    here = Path(__file__).resolve().parent
    if args.enabled:
        fixture, source = here.parents[1] / "stage190/storage/enabled", "enabled.xum"
    else:
        fixture, source = here.parents[1] / "stage191/initialization", "initial.xum"
    producer = [*BOX, "--ro-bind", exe, "/xumi", *libs([exe])]
    native = args.out / "native"
    native.mkdir()
    for case in (*CASES, "absent"):
        root = native / case
        root.mkdir()
        design = (fixture / source).read_text()
        flags = []
        if case == "absent":
            design = design.replace(" init DATA", "")
        else:
            save_report(root / "rows.hex", "".join(f"{w:05x}\n" for w in expected(case)))
            flags = ["--image", "DATA=rows.hex"]
        save_report(root / source, design)
        cmd = [*producer, "--ro-bind", fixture / "device.toml", "/data/device.toml",
               "--ro-bind", fixture / "pins.json", "/pins.json",
               "--bind", root.resolve(), "/work", "--chdir", "/work",
               "/xumi", "implement", source, *flags, "--device-data", "/data",
               "--pins", "/pins.json", "--seed", "1", "--out", "delivery"]
        run = subprocess.run(cmd, capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"},
                             stdin=subprocess.DEVNULL, timeout=60)
        save_report(root / "stderr.log", run.stderr)
        if case == "absent":
            if run.returncode != 1 or "uninitialized bits" not in run.stderr or (root / "delivery").exists():
                raise ValueError("missing initialization not rejected")
        elif run.returncode or json.loads(run.stdout)["implementation"] != "native":
            raise ValueError(f"{case}: producer failed")
    # Only the separate checker receives the original data. It cannot supply
    # any portion of the vendor image to the producer.
    mounts = ["--ro-bind", here / "readback.py", "/readback.py",
              "--ro-bind", here / "compare.py", "/compare.py",
              "--ro-bind", here.parent / "td/frames.py", "/frames.py",
              "--ro-bind", native.resolve(), "/native",
              "--ro-bind", args.samples.resolve(), "/samples",
              "--ro-bind", args.planes.resolve(), "/planes",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--chdir", "/tmp"]
    run = subprocess.run([*BOX, *mounts, "/usr/bin/python3", "-SB", "/compare.py", revision],
                         stdin=subprocess.DEVNULL, capture_output=True, env={"PATH": "/usr/bin:/bin"},
                         text=True, timeout=180)
    save_report(args.out / "report.json", run.stdout)
    save_report(args.out / "diagnostics.log", run.stderr)
    return run.returncode


if __name__ == "__main__":
    if __package__:
        raise SystemExit(main())
    if __file__ != "/compare.py":
        raise SystemExit("run python3 -B -m experiments.stage197.tdinit.compare")
    import sys
    print(json.dumps(compare(sys.argv[1]), indent=2))
