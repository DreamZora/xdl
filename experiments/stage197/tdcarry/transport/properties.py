"""Compare ordinary TD option changes with Xumi's independently generated fragments."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import re
import sys
import tomllib


def launch():
    from ....evidence_output import save_report
    from ...td.reports import require
    from ...tdclock.mesh import inspector
    from ...tdpins.compare import run
    from ..joint import REVISION, mount
    from .options import GROUPS, VERSIONS

    parser = ArgumentParser(description=__doc__)
    for key in ("original", "version", "pads", "native", "out"):
        parser.add_argument("--"+key, type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    args.out.mkdir()
    cmd = inspector()
    require(os.sched_getaffinity(0) == {3}, "pin this comparison to CPU 3")
    require((args.native/"revision.txt").read_text().strip() == REVISION, "Actions revision")
    save_report(args.out/"groups.json", json.dumps({k: GROUPS[k] for k in ("version", "pads")})+"\n")
    mount(cmd, args.out/"groups.json", "groups.json")
    mount(cmd, Path(__file__), "properties.py")
    mount(cmd, Path(__file__).with_name("audit.py"), "audit.py")
    for key in ("revision.txt", "device/v00.toml"):
        mount(cmd, args.native/key, key)
    for value in VERSIONS:
        name = f"v{value:02x}"
        for path in ("circuit.json", "layout.json", "image.bit", "report.json"):
            mount(cmd, args.native/name/"delivery"/path, "runs/"+name+"/"+path)
    for name in ("design.bit", "check.pnl"):
        mount(cmd, args.original/"td"/name, name)
    for key in ("version", "pads"):
        for name in GROUPS[key]:
            for path in ("sample.json", "td.log", "flow.tcl", "td/check.pnl", "td/design.bit"):
                mount(cmd, getattr(args, key)/name/path, key+"/"+name+"/"+path)
    proc = run([*cmd, "/usr/bin/python3", "-SB", "/properties.py"], args.out/"check.log")
    save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, "option comparison")


def pnl(path):
    text = path.read_text()
    return text[text.index("Pnl Version:"):]


def receipt(root, change, expected_pnl=Path("/check.pnl")):
    from frames import check

    sample = json.loads((root/"sample.json").read_bytes())
    step, = sample["steps"]
    check(sample["case"] == root.name and step["exit_code"] == 0 and not step["timeout"], root.name+" status")
    log = (root/"td.log").read_text(errors="replace")
    check(not re.search(r"\b(?:warning|error)\s*:", log, re.I), root.name+" diagnostics")
    original = Path("/version/original/flow.tcl").read_text()
    control = original.replace("\n\nreport_param", "\n"+change+"\nreport_param")
    check(original.count("\n\nreport_param") == 1 and (root/"flow.tcl").read_text() == control, "script")
    commands = re.findall(r'^RUN-1002 : start command "(set_param bitgen .*)"$', log, re.M)
    check(commands == ([change] if change else []), root.name+" commanded property")
    _, summary = log.split("Print Bitgen Property\n")
    settings = {}
    for line in summary.splitlines()[3:]:
        if "|" not in line:
            break
        field, setting, default, _ = line.split("|")
        settings[field.split()[-1]] = (setting.strip(), default.strip())
    defaults = dict(bin="off", gen_mask="off", tcl_afterstep="", tcl_beforestep="",
                    time_info="on", unused_io_status="pullup", version="0x00")
    expected = defaults.copy()
    if change:
        _, _, name, value = change.split()
        expected[name] = value
    check(settings == {k: (expected[k], v) for k, v in defaults.items()}, root.name+" actual property")
    check(pnl(root/"td/check.pnl") == pnl(expected_pnl), root.name+" placement or routing")
    return int(expected["version"], 16)


def check_suffix(change, suffix, expected):
    check(checksum_delta(change, suffix) == expected, "checksum suffix")


def delta_at_suffix(first, blocks, sums, slot):
    baseline, original = first
    delta = header_delta(original, sums)
    change = xor(baseline[slot], blocks[slot])
    suffixes = [sum(len(b)+extra for b in blocks[slot+1:]) for extra in (0, 2)]
    for suffix, found in zip(suffixes, delta, strict=True):
        check_suffix(change, suffix, found)
    return suffixes


def same_main_data(first, other):
    check(first == other, "main data changed")


def observe():
    groups = json.loads(Path("/groups.json").read_bytes())
    part = tomllib.loads(Path("/device/v00.toml").read_text())
    window = {w["bit"] for s in part["sites"] + part["switches"] for w in s.get("writes", [])}
    window.update(part["modes"]["ten"]["nodes"][0]["offsets"])
    check(len(window) == 2927, "scope")
    base = Path("/design.bit").read_bytes()
    origin = parse(base, "yadan_blink")
    values, matched, _ = command_values(base)
    check(matched and values["C1"][0] == 0, "base user code")
    header, _, body = base.partition(b"\n\n")
    reference = unpack(body)
    sums = checksums(header)
    native_base = Path("/runs/v00")
    blocks, original, initial = decode((native_base/"image.bit").read_bytes(), b"\0UMI")
    check(all(at(original, bit) == at(origin, bit) for bit in window), "base window")
    result = dict(revision=Path("/revision.txt").read_text().strip(), python=sys.version.split()[0],
                  td_cases=sum(map(len, groups.values())), window=len(window), board="not_run",
                  timing="not_verified", unknown=["C2", "C3", "CA", "C4"], version={}, pads={}, rejected=[])
    wrong = result["rejected"]
    pad_deltas = {}
    for group, changeset in groups.items():
        for name, command in changeset.items():
            root = Path("/", group, name)
            version = receipt(root, command)
            vendor = (root/"td/design.bit").read_bytes()
            frames = parse(vendor, "yadan_blink")
            fields, matched, reverse = command_values(vendor)
            check(matched and fields["C1"][0] == version, name+" version")
            changed = changes(frames, origin)
            text, _, binary = vendor.partition(b"\n\n")
            packets = unpack(binary)
            # Commands other than C1 and the full trailer must be invariant.
            check(packets[:8] == reference[:8] and packets[9:13] == reference[9:13] and
                  packets[-8:] == reference[-8:], name+" additional change")
            diff = xor(fields["C1"], values["C1"])
            if group == "pads":
                pad_deltas[name] = changed
                result["pads"][name] = dict(c1_low_bits=int.from_bytes(diff[1:], "big").bit_count(),
                                            affected_frames=len({bit//3904 for bit in changed}),
                                            payload_bits=len(changed), in_window=len(changed & window),
                                            reverse_matches=reverse)
                if name in ("pullup", "restore"):
                    same_main_data(origin, frames)
                    check(binary == body, name+" did not restore original payload and commands")
                else:
                    check(changed and any(diff[1:]), name+" has no effect")
                    wrong.append(name+": "+reject("main data changed", same_main_data, origin, frames))
                continue

            check(not changed and diff[1:] == bytes(3), name+" other bit changed")
            if name in ("original", "restore", "v00"):
                check(binary == body, name+" differs from archived base")
            if name in ("original", "restore"):
                result["version"][name] = dict(restored_body=True)
                continue
            run = Path("/runs", name)
            same_hardware(run, native_base)
            fragment = (run/"image.bit").read_bytes()
            tag = version.to_bytes(1, "big")+b"UMI"
            native, data, calculated = decode(fragment, tag)
            check(data == original and native[:3]+native[4:] == blocks[:3]+blocks[4:], name+" native payload")
            check(xor(packets[8], reference[8]) == xor(native[3], blocks[3]), name+" C1 record delta")
            td_lengths = delta_at_suffix((reference, sums), packets, checksums(text), 8)
            native_lengths = delta_at_suffix((blocks, initial), native, calculated, 3)
            check([a-b for a,b in zip(td_lengths, native_lengths, strict=True)] == [20, 24], name+" span")
            result["suffix_bytes"] = dict(TD=td_lengths, Xumi=native_lengths)
            result["version"][name] = dict(version=version, reverse_matches=reverse,
                                           matched_c1_delta=True, matched_checksum_deltas=4)
            if version == 0xa5:
                wrong.append(reject("register c1", decode, fragment, b"\x3cUMI"))
                for i, found in enumerate(header_delta(initial, calculated)):
                    error = reject("checksum suffix", check_suffix, xor(native[3], blocks[3]), td_lengths[i], found)
                    wrong.append(("blocks: ", "transfer: ")[i]+error)
    none, keeper = pad_deltas["none"], pad_deltas["keeper"]
    result["pad_positions"] = dict(none_keeper_overlap=len(none & keeper),
                                   pulldown_vs_union=len(pad_deltas["pulldown"] ^ (none | keeper)))
    result["status"] = "ok"
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    if __package__:
        launch()
    elif __file__ == "/properties.py":
        from audit import checksum_delta, checksums, command_values, decode, header_delta, same_hardware, unpack, xor
        from frames import check, parse
        from pins import at, changes
        from readback import reject
        observe()
    else:
        raise SystemExit("run python3 -B -m experiments.stage197.tdcarry.transport.properties")
