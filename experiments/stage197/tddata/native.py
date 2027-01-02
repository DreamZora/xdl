"""Full-file inspection of archived TD controls against independently parsed table equations."""
import argparse
import json
from pathlib import Path
import os
import re

if not __package__:
    import check as reference
    import predict
    from workloads import parse
    from frames import check


def grid(fields, locate, swapped):
    fields = fields.copy()
    fields["z0_F0"] = locate("x1y56z0")
    fields["z1_F0"] = locate("x1y56z1")
    check(len(fields) == 12, "missing roles")
    low = min(min(row) for row in fields.values())
    # All locations have the same local row orders, not the same order as
    # each other. The tile type is declared once; only its base is translated.
    locals_ = {k: [x-low for x in row] for k, row in fields.items()}
    anchor = fields["z0_F0"][0]
    offsets = {v for row in locals_.values() for v in row}
    check(len(offsets) == 192, "overlapping local fields")
    occupied = set()
    instances = []
    for x in range(1, 40):
        if x % 8 == 0:
            continue
        for y in range(1, 71):
            name = f"x{x}y{y}"
            base = low + locate(name+"z0")[0] - anchor
            occupied.update(base+n for n in offsets)
            instances.append(f'{{name="{name}",kind="pfb",x={x},y={y},base={base},ports={{}}}}')
    check(len(occupied) == 470400 and min(occupied) >= 0 and max(occupied) < 4915136, "field overlap")
    sites, modes, wires = [], [], []
    for key, indices in sorted(locals_.items()):
        pins = {p: key+p for p in "abcdq"}
        wires.extend(pins.values())
        binding = ",".join(f'{p}="{wire}"' for p, wire in pins.items())
        sites.append(f'{{name="{key}",mode="{key}",x=0,y=0,base=0,resources=["{key}"],pins={{{binding}}}}}')
        table = [indices[i ^ int(swapped)] for i in range(16)]
        modes.append(f"""[modes.{key}]
role="logic"
inputs=["a","b","c","d"]
output="q"
result="f"
nodes=[{{name="f",op="table",address=["a","b","c","d"],offsets={table}}}]""")
    return f"""schema=2
part="observed_fields"
package="read_only"
revision="table-grid-1"
requires=["tiles","logic","frames"]
bits=4915136
wires=[]
resources=[]
sites=[]
tiles=[
{", ".join(instances)}
]
[tile_types.pfb]
ports=[]
wires={json.dumps(wires)}
resources={json.dumps(sorted(fields))}
sites=[
{", ".join(sites)}
]
""" + "\n".join(modes) + "\n"


def command(data, checksum=False):
    trailer = ",reset=true,checksum=true" if checksum else ""
    return f"{{data={list(data)}{trailer}}}"


def template(source):
    # Use only outer commands from the first reference. No configuration
    # bytes, check words or output from implementation enter the site map.
    _, body = source.split(b"\n\n", 1)
    parts = []
    for i in range(13):
        n = int.from_bytes(body[:2], "big")//8
        packet, body = body[2:2+n], body[2+n:]
        if i == 8:
            check(packet[:4] == bytes.fromhex("c1000006"), "user code packet")
            parts.append("@USER")
        elif i == 12:
            parts.append(command(packet).replace("{data=", "{reset=true,data="))
        elif i >= 3:
            parts.append(command(packet[:-2], True))
        else:
            parts.append(command(packet))
    parts.extend(["{source=[0,488],checksum=true,zero_pad=4}",
                  "{source=[3904,488],repeat={count=1258},reset=true,checksum=true,zero_pad=4}",
                  "{zero_pad=15}", command(bytes.fromhex("f70000040000"), True),
                  *[command(bytes([255])*16)]*2, *["{zero_pad=1162}"]*4])
    return ",\n".join(parts)


def envelope(image, fixed, top):
    header, _ = image.split(b"\n\n", 1)
    date, = re.findall(rb"^# Date: ([0-9 /:]+)$", header, re.M)
    code, = re.findall(rb"^# USER CODE: ([01]{32})$", header, re.M)
    first = ("# Anlogic ASCII Bitstream\n# Version: Release_2026.2_SP1\n"
             f"# Design name: {top}\n# Architecture: eagle_s20\n# Package: EG4S20NG88\n"
             f"# Date: {date.decode()}\n# Bitstream CRC: ")
    second = "\n# USER CODE: "+code.decode()+"\n# Transfer CRC: "
    fields = [f"{{text={json.dumps(first)}}}", '{crc32_mpeg2="blocks"}',
              f"{{text={json.dumps(second)}}}", '{crc32_mpeg2="transfer"}', '{text="\\n\\n"}']
    frames = fixed.replace("@USER", command(bytes.fromhex("c1000006")+int(code, 2).to_bytes(4,"big"), True))
    return ('[recipe]\norder="msb"\ncrc="umts"\nblock_length=2\nheader=[' +
            ",".join(fields)+"]\nframes=[\n"+frames+"\n]\n")


def prepare():
    names = json.loads(Path("/cases.json").read_text())
    generated = Path("/prepared")
    locate = predict.predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    fields = json.loads(Path("/fields.json").read_text())
    part = grid(fields, locate, False)
    fixed = template((Path("/original")/names[0]).read_bytes())
    for i, name in enumerate(names):
        raw = (Path("/original")/name).read_bytes()
        root = Path("/new")/name
        sample = json.loads((root/"sample.json").read_bytes())
        top = sample["case"]["top"]
        placed = parse((root/"td/design.pnl").read_text(), sample["route_input"], top)
        expected = {site[:-2]+"."+site[-2:]+"_"+pin: value
                    for site, (_, tables) in placed.items() for pin, value in tables.items()}
        with (generated/f"{i}.json").open("x") as f:
            json.dump(expected, f)
        recipe = envelope(raw, fixed, top)
        with (generated/f"{i}.toml").open("x") as f:
            f.write(part + recipe)
        if i == 0:
            with (generated/"wrong.toml").open("x") as f:
                f.write(grid(fields, locate, True) + recipe)
            header, body = raw.split(b"\n\n", 1)
            mutations = {"missing": header+b"\n\n"+body[:42]+body[54:],
                         "package": raw.replace(b"EG4S20NG88", b"EG4A20NG88", 1)}
            for tag, offset in (("header", header.index(b"Bitstream CRC: ")+len(b"Bitstream CRC: ")),
                                ("last", len(header)+2+154+1258*496+2)):
                mutations[tag] = raw[:offset]+bytes([raw[offset]^1])+raw[offset+1:]
            for tag, data in mutations.items():
                with (generated/(tag+".bad")).open("xb") as f:
                    f.write(data)


def main():
    from ...stage133bind.sandbox import libs
    from ...evidence_output import save_report
    from ..tdpins.compare import run
    from .boards import PILOT, OTHERS
    from .__main__ import LABELS
    from ..td.reports import require

    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("kit", "history", "pilot", "others", "fields", "training", "planes", "package", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    args = cli.parse_args()
    revision = (args.kit/"revision.txt").read_text().strip()
    require(revision == "82d32371ccb1cbf5413bc7e1ceba75e3b120ebdd256c134e185419b5020ebbd4", "program")
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    here = Path(__file__).resolve().parent
    files = out/"prepared"
    files.mkdir()
    reader = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
              "--symlink", "usr/lib64", "/lib64", "--ro-bind", args.package.resolve()/"td.log", "/package/td.log",
              "--ro-bind", args.training.resolve(), "/training", "--ro-bind", args.fields.resolve(), "/fields.json",
              "--bind", files, "/prepared", "--chdir", "/tmp"]
    for key, src in dict(sites="sites", check="check", predict="predict", projection="compare",
                         readback="../tdtruth/readback", frames="../td/frames", workloads="workloads",
                         native="native").items():
        reader.extend(["--ro-bind", (here/(src+".py")).resolve(), "/"+key+".py"])
    for name in ("first", *(f"plane{i}" for i in range(5))):
        reader.extend(["--ro-bind", (args.planes/name).resolve(), "/planes/"+name])
    names = PILOT + OTHERS
    for key, obj in (("tables", LABELS), ("cases", names)):
        path = out/(key+".json")
        save_report(path, json.dumps(obj)+"\n")
        reader.extend(["--ro-bind", path, "/"+path.name])
    images = [(args.history/name/"td/design.bit").resolve(strict=True) for name in names]
    for name, image in zip(names, images, strict=True):
        source = args.pilot if name in PILOT else args.others
        reader.extend(["--ro-bind", (source/name).resolve(strict=True), "/new/"+name,
                       "--ro-bind", image, "/original/"+name])
    prep = run([*reader, "/usr/bin/python3", "-SB", "/native.py"], out/"prepare.log")
    require(prep.returncode == 0, "cannot prepare isolated inputs")
    exe = (args.kit/"xumi").resolve(strict=True)
    tool = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/tmp"]
    stats = dict(revision=revision, cases={}, faults=[], tables=0)
    for i, name in enumerate(names):
        expected = json.loads((files/f"{i}.json").read_text())
        require(all(re.fullmatch(r"x\d+y\d+\.z[0-3]_[FG][01]", key) for key in expected), "site keys")
        options = [item for key in expected for item in ("--site", key)]
        def query(label, image=images[i], model=files/f"{i}.toml", reject=False):
            proc = run([*tool, "--ro-bind", model, "/data/device.toml", "--ro-bind", image, "/image.bit",
                        "/xumi", "device", "inspect", "/data", "--image", "/image.bit", *options],
                       out/(label+".log"))
            if reject:
                require(proc.returncode == 1 and "E_DEVICE_INSPECT" in proc.stderr and not proc.stdout, label)
                stats["faults"].append(label)
                return None
            require(proc.returncode == 0, label)
            receipt = json.loads(proc.stdout)
            require(receipt["sites"] == 29400 and receipt["image"] == dict(
                bytes=image.stat().st_size, packets=1280, skipped=0, trimmed_bytes=0), "transport")
            actual = {}
            for result in receipt["matches"]:
                values = result["values"]
                require(len(values) == 16 and all(type(x) is bool for x in values), "logical values")
                actual[result["site"]] = sum(n << j for j, n in enumerate(values))
            require(actual.keys() == expected.keys(), "incomplete sites")
            return actual
        first = query(f"read-{i}")
        require(first == expected, "function mismatch")
        if i == 0:
            for tag in ("header", "missing", "last", "package"):
                query(tag, image=files/(tag+".bad"), reject=True)
            swapped = query("swapped", model=files/"wrong.toml")
            require(swapped != expected, "swapped address accepted")
            stats["wrong_tables"] = sum(swapped[k] != v for k,v in expected.items())
            require(query("restore") == first, "restore")
        stats["cases"][name] = dict(tables=len(first), bytes=images[i].stat().st_size)
        stats["tables"] += len(first)
    require(stats["tables"] == 1118, "wrong number of declarations")
    save_report(out/"summary.json", json.dumps(stats, indent=2)+"\n")


if __name__ == "__main__":
    if __package__:
        raise SystemExit(main())
    prepare()
