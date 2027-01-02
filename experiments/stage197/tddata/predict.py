"""Predict physical table rows before the vendor placements under test are visible."""
import argparse
import json
import os
from pathlib import Path
import re

if __package__:
    from .sites import BOUNDARIES, TEST, SAMPLES
    from .__main__ import LABELS
    from .compare import REVISION
else:
    from sites import BOUNDARIES, TRAIN, TEST, SAMPLES
    from frames import check, Difference
    import readback as control
    import check as reference
    import projection
    LABELS = json.loads(Path("/tables.json").read_text())


def cases(site):
    return SAMPLES | (LABELS if site in (TEST[1], BOUNDARIES[1]) else {})


def capture(parent, site, inputs, wires):
    parts = re.fullmatch(r"x(\d+)y(\d+)z([01])", site).groups()
    base = None
    images = {}
    for name, table in inputs.items():
        root = Path(parent) / site / name
        check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD exit")
        init = control.truth({i for i in range(16) if int(table, 16) >> i & 1})
        pnl = (root/"td/design.pnl").read_text()
        routes, attrs = reference.parse(pnl, init, wires, tile_name=site.split("z")[0],
                                       offset=parts[-1], local=False)
        log = (root/"td.log").read_text(errors="replace")
        count, = re.findall(r"Init pips completely, net num: 6, pip num: (\d+)", log)
        check(int(count) > 0, "zero routes")
        view = control.hardware(root, init, site=parts, pips=int(count))
        identity = routes, attrs, count, view
        if base is None:
            base = identity
        check(identity == base, "changed placement, ordered connections or timing")
        images[name] = control.payload((root/"td/design.bit").read_bytes())
    return images


def differences(sample, base):
    bits = set()
    for frame, word in control.delta(sample, base).items():
        while word:
            bit = (word & -word).bit_length()-1
            bits.add(frame * 3904 + 3903 - bit)
            word ^= 1 << bit
    return bits


def moved(rows, shift, second):
    return [rows[i ^ second] + shift for i in range(len(rows))]


def coordinates(site):
    return tuple(map(int, re.fullmatch(r"x(\d+)y(\d+)z(\d+)", site).groups()))


def predictor(wires):
    positions, inverted, *_ = reference.calibration()
    check(not any(inverted), "origin polarity")
    origin = [3904 * frame + 3903 - bit for frame, bit in positions]
    shifts = []
    for site in TRAIN:
        pair = capture("/training", site, {k: SAMPLES[k] for k in ("first", "inverse")}, wires)
        field = differences(pair["inverse"], pair["first"])
        check(len(field) == 16, "training size")
        offset = min(field) - min(origin)
        predicted = moved(origin, offset, coordinates(site)[2])
        check(set(predicted) == field, "training shape")
        verify(pair["first"], predicted, 0x0962)
        shifts.append(offset)
    dx, down, dz, group, centre = shifts

    def predict(site, *, include_group=True, former=False):
        x, y, z = coordinates(site)
        shift = dx*(x-1) + down*(56-y) + dz*z
        if include_group:
            shift += (x//8)*(group - 8*dx)
        crossings = int(y <= 35) if former else (y < 54) + (y < 18)
        shift += crossings * (centre - 21*down)
        return moved(origin, shift, z)

    return predict


def calibrate(wires):
    predict = predictor(wires)
    # Do not reuse the original sample's SDF at a different placement.
    source = Path("/window.toml").read_text()
    source = re.sub(r"^arcs = \[.*?\]\n(?=\n)", "", source, flags=re.S | re.M)
    source = re.sub(r"^(?:timing_source|delay_ps) = .*?\n", "", source, flags=re.M)
    source = source.replace('"timing", ', '').replace("sdf-local-r1", "table-projection-r1")
    for site in TEST + BOUNDARIES:
        rows = predict(site)
        check(len(set(rows)) == 16 and min(rows) >= 0 and max(rows) < 1259*3904, "extent")
        text = source.replace('"@rows"', json.dumps(rows))
        check("@" not in text, "incomplete declaration")
        folder = Path("/model") / site
        folder.mkdir()
        with (folder/"device.toml").open("x") as f:
            f.write(text)
    return dict(rows={k: predict(k) for k in TEST + BOUNDARIES},
                former={k: predict(k, former=True) for k in TEST + BOUNDARIES},
                no_group=predict(BOUNDARIES[5], include_group=False))


def verify(frames, rows, value):
    for i, address in enumerate(rows):
        frame, pos = divmod(address, 3904)
        level = frames[frame][pos//8] >> (7 - pos % 8) & 1
        check(level == (value >> i & 1), "truth order")


def compare(wires):
    private = json.loads(Path("/prediction.json").read_text())
    report = {}
    faults = []
    for site in TEST + BOUNDARIES:
        rows = private["rows"][site]
        tables = cases(site)
        images = capture("/validation", site, tables, wires)
        actual = differences(images["inverse"], images["first"])
        check(len(actual) == 16, "validation size")
        native = {}
        for name, table in tables.items():
            folder = Path("/native")/site/name/"delivery"
            value = int(table, 16)
            projection.circuit(folder, value)
            data = projection.frames((folder/"image.bit").read_bytes())
            verify(data, rows, value)
            check(sum(int.from_bytes(p, "big").bit_count() for p in data) == value.bit_count(),
                  "additional fields")
            native[name] = data
        hit = actual == set(rows)
        result = dict(cases=len(tables), td_changed_bits=len(actual),
                      positions_matched=len(actual & set(rows)), mask_equal=hit)
        report[site] = result
        if not hit:
            result["first_difference"] = "changed position"
            continue
        for name, table in tables.items():
            try:
                verify(images[name], rows, int(table, 16))
                check(control.delta(images[name], images["first"]) ==
                      control.delta(native[name], native["first"]), "payload difference")
            except Difference as error:
                result["first_difference"] = f"{name}: {error}"
                break
        else:
            result["matched"] = True
        if site == TEST[0]:
            swapped = rows.copy()
            swapped[0], swapped[1] = swapped[1], swapped[0]
            faults.append(control.reject("truth order", verify, native["first"], swapped, 0x0962))
            faults.append(control.reject("truth order", verify, native["first"], rows, 0xf69d))
            def identity(addresses):
                check(len(addresses) == 16, "missing field")
                check(set(addresses) == actual, "site prediction")
            faults.append(control.reject("missing field", identity, rows[:-1]))
            faults.append(control.reject("site prediction", identity, private["rows"][TEST[1]]))
            identity(rows)
        if site in (TEST[1], BOUNDARIES[1]):
            faults.append(control.reject("truth order", verify, images["plane0"],
                                         moved(rows, 0, 1), int(LABELS["plane0"], 16)))
            verify(images["plane0"], rows, int(LABELS["plane0"], 16))
        if site == BOUNDARIES[5]:
            def crossed(addresses):
                check(set(addresses) == actual, "column group")
            faults.append(control.reject("column group", crossed, private["no_group"]))
            crossed(rows)
        result["former_failed"] = set(private["former"][site]) != actual
    incorrect = {k for k, v in report.items() if v.get("former_failed")}
    expected = {TEST[3], TEST[6], *(BOUNDARIES[i] for i in (0, 1, 5, 6, 7, 8))}
    return dict(revision=projection.REVISION, training=len(TRAIN), sites=report, rejected=faults,
                passed=all(v.get("matched") for v in report.values()) and len(faults) == 7
                and incorrect == expected)


def main():
    from ...evidence_output import save_report
    from ...stage133bind.sandbox import libs
    from ..tdpins.compare import run
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("kit", "out", "training", "package", "planes"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--validation", type=Path, help="only for verification of completed predictions")
    parser.add_argument("--boundaries", type=Path)
    args = parser.parse_args()
    if (args.kit/"revision.txt").read_text().strip() != REVISION:
        parser.error("expected " + REVISION)
    os.umask(0o077)
    out = args.out.resolve()
    here = Path(__file__).resolve().parent
    reader = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.package.resolve()/"td.log", "/package/td.log", "--chdir", "/tmp"]
    for key, src in dict(sites="sites", check="check", predict="predict", projection="compare",
                         readback="../tdtruth/readback", frames="../td/frames").items():
        reader.extend(["--ro-bind", (here/(src+".py")).resolve(), "/"+key+".py"])
    command = ["/usr/bin/python3", "-SB", "/predict.py"]
    if args.validation:
        if not args.boundaries:
            parser.error("supply both observed and unseen controls")
        for sites, source in ((TEST, args.validation), (BOUNDARIES, args.boundaries)):
            for site in sites:
                reader.extend(["--ro-bind", (source/site).resolve(strict=True), "/validation/"+site])
        result = run([*reader,
                      "--ro-bind", out/"native", "/native",
                      "--ro-bind", out/"prediction.json", "/prediction.json",
                      "--ro-bind", out/"tables.json", "/tables.json", *command, "verify"], out/"verify.log")
        save_report(out/"report.json", result.stdout)
        return result.returncode
    out.mkdir()
    dest = out/"model"
    dest.mkdir()
    save_report(out/"tables.json", json.dumps(LABELS)+"\n")
    for name in ("first", *(f"plane{i}" for i in range(5))):
        reader.extend(["--ro-bind", (args.planes/name).resolve(), "/planes/"+name])
    result = run([*reader, "--ro-bind", args.training.resolve(), "/training",
                  "--ro-bind", out/"tables.json", "/tables.json",
                  "--ro-bind", here/"window.toml", "/window.toml",
                  "--bind", dest, "/model", *command, "calibrate"], out/"calibrate.log")
    if result.returncode:
        return result.returncode
    save_report(out/"prediction.json", result.stdout)
    exe = (args.kit/"xumi").resolve(strict=True)
    producer = ["--ro-bind", exe, "/xumi", *libs([exe]),
                "--ro-bind", here/"truth_probe.xum", "/truth_probe.xum",
                "--ro-bind", here/"pins.json", "/pins.json"]
    for site in TEST + BOUNDARIES:
        for name, mask in cases(site).items():
            work = out/"native"/site/name
            work.mkdir(parents=True)
            proc = run([*producer, "--ro-bind", dest/site, "/data", "--bind", work, "/work",
                        "--chdir", "/work", "/xumi", "implement", "/truth_probe.xum",
                        "-P", f"T={int(mask,16)}", "--device-data", "/data", "--pins", "/pins.json",
                        "--seed", "1", "--out", "delivery"], work/"stderr.log")
            if proc.returncode or json.loads(proc.stdout)["implementation"] != "native":
                raise ValueError("failed projection: "+site+"/"+name)
    return 0


if __name__ == "__main__":
    if __package__:
        raise SystemExit(main())
    import sys
    wires = reference.pads(Path("/package/td.log").read_text(errors="replace"))
    if sys.argv[1] == "calibrate":
        print(json.dumps(calibrate(wires)))
    elif sys.argv[1] == "verify":
        result = compare(wires)
        print(json.dumps(result, indent=2))
        raise SystemExit(0 if result["passed"] else 1)
