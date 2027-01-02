"""Check actual logic cones, including cases TD chose to split onto extra cells."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import re
import sys

if not __package__:
    import projection
    from frames import check
    from readback import payload, reject, delta
    from reader import changed
    from func5_check import displacement

TABLES = {6:0x62D983B2A6C50962, 7:0xC2713F65F0A7DC1062D983B2A6C50962}


def decode(frames, locations):
    result = 0
    for i, address in enumerate(locations):
        index, pos = divmod(address, 3904)
        result |= (frames[index][pos//8] >> (7-pos%8) & 1) << i
    return result


def inputs(n):
    return {pin+"_dup_1": sum(((x >> i) & 1) << x for x in range(1<<n))
            for i,pin in enumerate("abcdefg"[:n])}


def evaluate(n, lut, signals):
    result = 0
    for x in range(1<<n):
        address = sum((wire >> x & 1) << i for i, wire in enumerate(signals))
        result |= ((lut >> address) & 1) << x
    return result


def driver(text):
    out, = re.findall(r"\.do\(\{(?:open_n\d+,){3}([^}]+)\}\),\s*\.opad\(y\)", text)
    return out


def gate_function(gate, n):
    units = re.findall(r"AL_MAP_LUT(\d) #\(.*?\.INIT\(\d+'([bh])([0-9a-fA-F]+)\)\).*?"
                       r"\w+ \(\n(.*?)\)\);", gate, re.S)
    check([int(k) for k, *_ in units] == [n-1, n-1, 3], "behavioral split")
    values = inputs(n)
    for size, kind, raw, body in units:
        ports = dict(re.findall(r"\.(\w)\((\w+)", body))
        signals = [values[pin] for pin in (ports[p] for p in "abcdef"[:int(size)])]
        values[ports["o"]] = evaluate(n, int(raw, 16 if kind == "h" else 2), signals)
    return values[driver(gate)]


def controls():
    fields = json.loads(Path("/fields.json").read_text())
    # Only earlier observations, not actual wide TD payloads, supply these fields.
    earlier = json.loads(Path("/prediction.json").read_text())["rows"]
    step = displacement()
    z0 = [i - 2*step for i in earlier["x3y54z0"]]
    here, down = (changed(payload(Path(parent,"first/td/design.bit").read_bytes()),
                          payload(Path(parent,"inverse/td/design.bit").read_bytes()))
                  for parent in ("/origin", "/m1"))
    origin = [i - (min(z0)-min(here)) for i in z0]
    check(set(origin) == here, "old M coordinates")
    fields["z0_F0"] = origin
    fields["z1_F0"] = [origin[i^1]+min(down)-min(here) for i in range(16)]
    check(set(fields["z1_F0"]) == down, "second M coordinates")
    centre = changed(payload(Path("/centre/first/td/design.bit").read_bytes()),
                     payload(Path("/centre/inverse/td/design.bit").read_bytes()))
    correction = min(centre)-min(here)-21*step
    shift = json.loads(Path("/shift.json").read_text())["x3y54"]
    def locate(x,y,z,kind):
        if (x,y) == (3,54):
            offset = shift
        else:
            check(x == 1 and 35 < y < 54, "unregistered location")
            offset = step*(56-y)+correction
        return [pos+offset for pos in fields[f"z{z}_{kind}"]]
    return locate


def physical(root, n, expected, locate, fixed):
    check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD exit")
    log = (root/"td.log").read_text(errors="replace")
    check("Build number = 6.2.3.218141" in log and not re.search("error:|warning:", log, re.I), "tool")
    check("import_device eagle_s20.db -package EG4S20NG88 -speed NA" in log and
          "set_param flow thread 1" in log and "set_param place seed 1" in log, "tool options")
    td = root/"td"
    data = payload((td/"design.bit").read_bytes())
    area = (td/"route.area").read_text()
    pins = re.findall(r"^\s*(\w+)\s+(INPUT|OUTPUT)\s+P(\d+)\s+LVCMOS33\s", area, re.M)
    check(sorted(pins) == [(p, "INPUT", str(i)) for p,i in zip("abcdefg"[:n], (2,3,4,5,11,12,13))]
          + [("y","OUTPUT","10")] and re.search(r"^#reg\s+0\s",area,re.M), "pin order")
    pnl = (td/"design.pnl").read_text()
    gate = (td/"gate.v").read_text()
    route = (td/"route.v").read_text()
    for pin in "abcdefg"[:n]:
        check(all(f".ipad({pin}),\n    .di({pin}_dup_1)" in text for text in (route,gate)), "input net")
    sdf = re.sub(r"^\s*\(DATE [^\n]+$", "", (td/"route.sdf").read_text(), flags=re.M)
    if fixed is None:
        check(gate_function(gate,n) == expected, "mapped RTL")
    values = inputs(n)
    values["1'b0"] = 0
    blocks = re.findall(r"EG_PHY_([LM])SLICE #\((.*?)\n    (\w+) \(\n(.*?)\)\);", route, re.S)
    expected_locs = {(3,54,z) for z in fixed} if fixed else (
        {(1,53,2),(1,46,1)} if n == 6 else {(1,50,2),(1,50,3),(1,45,0)})
    check(len(blocks) == len(expected_locs), "slice count")
    observations = {}
    mids = []
    for kind, attrs, cell, terms in sorted(blocks):
        instance = pnl.split("\n\tinstance "+cell+"\n")[1].split("\n\t}")[0]
        x,y,z = map(int, re.search(r"location x(\d+)y(\d+)_(\d+);", instance).groups())
        site = (x,y,z)
        check(site in expected_locs and ((kind == "L") == (z>=2)), "location")
        expected_locs.remove(site)
        check('.MODE("LOGIC")' in attrs and "MODE:LOGIC" in instance, "logic mode")
        ports = {k:list(reversed(v.split(","))) for k,v in re.findall(r"\.(\w+)\(\{([^}]+)\}\)", terms)}
        row_words = {}
        for label, raw in re.findall(r"\.INIT_LUT([FG]?\d)\(16'b([01]{16})\)", attrs):
            if label == "1":
                check(int(raw,2) == 0, "unused M field")
                continue
            key = "F0" if label == "0" else label
            word = decode(data, locate(*site, key))
            check(word == int(raw,2), "routed INIT differs from payload")
            row_words[key] = word
            observations[f"z{z}_{key}"] = word
        if kind == "L":
            check(len(row_words) == 4 and '.LSFMUX0("FUNC5")' in attrs and
                  '.LSFMUX1("FUNC5")' in attrs, "paired L")
            check(all(ports[pin] == [pin+"_dup_1"]*2 for pin in "abcde"), "L input order")
            words = [row_words[f"F{i}"] | (row_words[f"G{i}"] << 16) for i in range(2)]
            if fixed or n == 7:
                check('.LSFXMUX0("FUNC6")' in attrs and ports["mi"][0] == "f_dup_1"
                      and "LSFXMUX0:FUNC6" in instance and "FUNC7" not in instance, "MI selector")
                check(f"x{x}y{y}.slice[{z}].fx[0]," in pnl, "FX outlet")
                mids.append(words[0] | (words[1]<<32))
                values[ports["fx"][0]] = evaluate(n, mids[-1], [values[p+"_dup_1"] for p in "abcdef"])
            else:
                check("LSFXMUX0:FUNC6" not in instance and "f" in ports, "split halves")
                for j, word in enumerate(words):
                    values[ports["f"][j]] = evaluate(n, word, [values[p+"_dup_1"] for p in "abcde"])
        else:
            lut = row_words["F0"]
            signals = []
            for i,pin in enumerate("abcd"):
                if pin in ports:
                    signals.append(values[ports[pin][0]])
                else:
                    # Do not assume what an unconnected terminal reads.
                    check(all((lut>>r & 1) == (lut>>(r^(1<<i)) & 1) for r in range(16)),
                          "floating selector affects truth")
                    signals.append(0)
            values[ports["f"][0]] = evaluate(n, lut, signals)
    check(not expected_locs and values[driver(route)] == expected, "routed function")
    if not fixed:
        return dict(logical_rows=1<<n, explicit_fields=len(observations), func6=len(mids),
                    func7=0, auxiliary_selectors=1)
    check(sdf.count("IOPATH mi[0] fx[0]") == len(mids), "MI delays")
    signature = [re.sub(r"(INIT_LUT[FG]\d)[=(]16'b[01]{16}", r"\1",
                        text[text.index(token):]) for text, token in ((pnl,"Pnl Version:"),
                                                                    (gate,"module truth_probe"),
                                                                    (route,"module truth_probe"))]
    return data, observations, (signature, sdf)


def match(frames, rows, expected):
    check(decode(frames,rows) == expected, "row mismatch")


def verify():
    locate = controls()
    behaviors = {}
    for n, value in TABLES.items():
        size = 1<<(n-1)
        swapped = (value >> size) | (value & ((1<<size)-1)) << size
        for name, table in dict(first=value, swapped=swapped).items():
            behaviors[f"{n}_{name}"] = physical(Path("/behavior")/f"lut{n}"/name, n, table, locate, None)
    cases = {}
    rejected = []
    for config, active in (("z2",(2,)), ("z3",(3,)), ("pair",(2,3))):
        n = 5+len(active)
        rows = [a for z in active for field in ("F0","G0","F1","G1") for a in locate(3,54,z,field)]
        boundary = [0,31,32,63] + ([64,127] if n == 7 else [])
        edits = dict(first=TABLES[n], **{f"b{i}":TABLES[n]^(1<<i) for i in boundary}, restore=TABLES[n])
        cases[config] = {}
        for case, expected in edits.items():
            print(config,case,file=sys.stderr)
            actual, cells, identity = physical(Path("/physical")/config/case, n, expected, locate,
                                               active + ((0,) if n==7 else ()))
            root = Path("/native")/config/case/"delivery"
            raw = (root/"image.bit").read_bytes()
            data = projection.frames(raw)
            report = json.loads((root/"report.json").read_text())
            check(report["board"] == "not_run" and report["timing_analysis"]["coverage"]["missing_paths"] == n,
                  "scope")
            if case == "first":
                baseline, original, reference, stable = identity, actual, data, raw
            if case == "restore":
                check(raw == stable, "rollback")
            check(identity == baseline, "ordered routes or other properties changed")
            check(delta(actual, original) == delta(data, reference), "complete difference")
            match(actual, rows, expected)
            match(data, rows, expected)
            check(set(changed(data, reference)) == ({rows[int(case[1:])]} if case.startswith("b") else set()),
                  "boundary bit")
            selector = 0
            if n == 7:
                selector = decode(data, locate(3,54,0,"F0"))
                check(selector == cells["z0_F0"] == 0xE4E4, "explicit M selector")
                check(all((selector>>i & 1) == (i >> (1+(i&1)) & 1) for i in range(16)), "selector inputs")
            check(sum(int.from_bytes(p,"big").bit_count() for p in data)
                  == expected.bit_count()+selector.bit_count(), "unexpected content")
            if case == "first":
                mid = len(rows)//2
                corrupted = bytearray(raw)
                corrupted[-6] ^= 1
                rejected.extend([reject("row mismatch", match, data, rows[mid:]+rows[:mid], expected),
                                 reject("row mismatch", match, data, rows[1:]+rows[:1], expected),
                                 reject("row mismatch", match, data, rows, expected ^ (1<<(mid-1))),
                                 reject("CRC 1258", projection.frames, corrupted)])
                match(projection.frames(raw), rows, expected)
            cases[config][case] = len(changed(actual,original))
    return dict(behavioral=behaviors, projected=cases, rejected=rejected, restored=True,
                revision=projection.REVISION)


def main():
    from ...evidence_output import save_report
    from ..tdpins.compare import run
    cli = ArgumentParser(description=__doc__)
    for field in ("prepared", "predictions", "training", "origin", "behavior", "physical", "native", "out"):
        cli.add_argument("--"+field, type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.out.mkdir()
    here = Path(__file__).resolve().parent
    reader = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--chdir", "/tmp"]
    for src, target in ((here/"wide_check.py", "wide_check.py"), (here/"fixtures.py", "fixtures.py"),
                        (here/"reader.py", "reader.py"), (here/"func5_check.py", "func5_check.py"),
                        (here.parent/"tdtruth/readback.py", "readback.py"),
                        (here.parent/"td/frames.py", "frames.py"), (here.parent/"tddata/check.py", "check.py"),
                        (here.parent/"tddata/compare.py", "projection.py"),
                        (args.prepared/"model/shift.json", "shift.json"), (args.prepared/"fields.json","fields.json"),
                        (args.predictions/"prediction.json","prediction.json"), (args.training/"x1y56z1","m1"),
                        (args.origin,"origin"), (args.training/"x1y55z0","down"),
                        (args.training/"x1y35z0","centre"), (args.behavior,"behavior"),
                        (args.physical,"physical"), (args.native,"native")):
        reader.extend(["--ro-bind",src.resolve(strict=True),"/"+target])
    proc = run([*reader,"/usr/bin/python3","-SB","/wide_check.py"], args.out/"verify.log")
    save_report(args.out/"report.json", proc.stdout)
    return proc.returncode


if __name__ == "__main__":
    if __package__:
        raise SystemExit(main())
    print(json.dumps(verify(), indent=2))
