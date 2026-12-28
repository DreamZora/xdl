"""SDC emission and independent checks on the clock domain, phase and exact path."""

from math import gcd, isfinite
import struct
from pathlib import Path
import re

from ..timing.common import fs, identity, require
from ..timing.sg13g2 import LIBRARY_PREFIX


def sdc(clocks, chains):
    lines = []
    for name, clock in clocks.items():
        if clock["generated"]:
            lines.append(f"create_generated_clock -name {name} -source [get_pins divider/CLK] "
                         "-divide_by 2 [get_pins divider/Q]")
        else:
            lines.append(f"create_clock -name {name} -period {clock['period']} "
                         f"-waveform {{{clock['rising']} {clock['falling']}}} [get_ports {name}]")
    for chain in chains:
        if chain["waived"]:
            src, meta, _ = chain["cells"]
            lines.append(f"set_false_path -from [get_pins dut/{src}/CLK] -to [get_pins dut/{meta}/D]")
    return "\n".join(lines)+"\n"


def queries(chains):
    for chain in chains:
        for index in (0, 1):
            a, b = chain["cells"][index:index+2]
            yield chain, index, f"dut/{a}/Q", f"dut/{b}/D"


def program(inputs, chains):
    pins = " ".join(f"{a} {b}" for _, _, a, b in queries(chains))
    body = f"set pairs {{{pins}}}\n"+Path(__file__).with_name("check.tcl").read_text()
    token = identity([inputs, body])
    return token, f'set token {token}\nputs "BEGIN $token"\n'+body


def read_clocks(header, clocks):
    rows = re.findall(r"^(\w+)\s+([.\d]+)\s+([.\d]+)\s+([.\d]+)( \(generated\))?$", header, re.M)
    actual = {name: (fs(period), fs(rise), fs(fall), bool(generated))
              for name, period, rise, fall, generated in rows}
    expected = {name: (fs(c["period"]), fs(c["rising"]), fs(c["falling"]), c["generated"])
                for name, c in clocks.items()}
    require(len(rows) == len(expected) and actual == expected, "E_CLOCK",
            f"expected {expected}, got {actual} (fs)")


def read_constraints(effective, clocks, chains):
    """Check the actual clock sources and exception selectors written back by OpenSTA."""
    lines = re.sub(r"\\\n\s*", " ", effective).splitlines()
    actual = [line for line in lines if line and not line.startswith(("#", "current_design "))]
    expected = []
    for name, clock in clocks.items():
        if clock["generated"]:
            expected.append(f"create_generated_clock -name {name} -source [get_pins {{divider/CLK}}] "
                            "-divide_by 2 [get_pins {divider/Q}]")
        else:
            # write_sdc rounds clock fields to 4 decimals. Check times from the 6-digit report.
            expected.append(f"create_clock -name {name} [get_ports {{{name}}}]")
    actual = [re.sub(r" -period [\d.]+ -waveform \{[\d.]+ [\d.]+\}", "", line) for line in actual]
    for chain in chains:
        if chain["waived"]:
            a, b, _ = chain["cells"]
            expected.append(f"set_false_path -from [get_pins {{dut/{a}/CLK}}] -to [get_pins {{dut/{b}/D}}]")
    require(sorted(expected) == sorted(actual), "E_SDC", f"unexpected effective constraints: {actual}")


def binary32(value):
    return struct.unpack("=f", struct.pack("=f", value))[0]


def check_times(text, reported, mode, status, where):
    """Check seconds before OpenSTA's separate single-precision ns conversions."""
    rows = re.findall(r"^PATH_SECONDS(?: (.*))?$", text, re.M)
    require(len(rows) == 1 and len(rows[0].split()) == 3, "E_SLACK", where)
    try:
        values = tuple(map(float, rows[0].split()))
        require(all(isfinite(x) and binary32(x) == x for x in values), "E_SLACK", where)
        # OpenSTA 2.0.17 converts each time separately, with a float ns scale.
        for value, field in zip(values, reported, strict=True):
            rendered = format(binary32(value / binary32(1e-9)), ".6f")
            require(field == rendered, "E_SLACK", f"{where}: expected {rendered}, got {field}")
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"E_SLACK: {where}: inconsistent path times") from exc
    arrival, required, slack = values
    delta = required - arrival if mode == "max" else arrival - required
    require(abs(slack - delta) <= 2e-15 and status == ("VIOLATED" if slack < 0 else "MET")
            and (fs(reported[2]) < 0) == (slack < 0), "E_SLACK", where)


def observation(text, chain, i, start, end, mode, clocks):
    where = f"{chain['key']} stage {i+1} {mode}"
    require(text.startswith(f"OBSERVED {start} {end}\n") and
            f"Path Group: {chain['clocks'][i+1]}\nPath Type: {mode}\n" in text, "E_PATH", where)
    edges = re.findall(r"^\s*[-.\d]+\s+([-.\d]+)\s+clock (\S+) \(rise edge\)$", text, re.M)
    require(len(edges) == 2 and text.count("clock network delay (ideal)") == 2, "E_EDGE", where)
    phases, periods, times = [], [], []
    for j, (time, name) in enumerate(edges):
        port, edge = chain["clocks"][i+j], chain["edges"][i+j]
        expected = port+"'" if edge == "falling" else port
        title, pin = (("Startpoint", start), ("Endpoint", end))[j]
        line = f"{title}: {pin.rsplit('/', 1)[0]} (rising edge-triggered flip-flop clocked by {expected})"
        require(name == expected and line in text.splitlines(), "E_EDGE", f"{where}: expected {line}")
        period, phase = fs(clocks[port]["period"]), fs(clocks[port][edge])
        require((fs(time)-phase) % period == 0, "E_EDGE", f"{where}: unexpected edge at {time} ns")
        phases.append(phase)
        periods.append(period)
        times.append(fs(time))
    # Positive setup window, nearest non-positive hold window on the same two waveforms.
    step = gcd(*periods)
    setup = (phases[1]-phases[0]) % step or step
    interval = setup if mode == "max" else setup-step
    require(times[1]-times[0] == interval, "E_PHASE", f"{where}: expected interval {interval} fs, got {times}")
    values = re.findall(r"^\s*([-.\d]+)\s+slack \((MET|VIOLATED)\)$", text, re.M)
    require(len(values) == 1, "E_SLACK", where)
    slack, status = values[0]
    arrival, required = (re.findall(rf"^\s*([-.\d]+)\s+data {field} time$", text, re.M)
                         for field in ("arrival", "required"))
    require(len(arrival) == len(required) == 2 and fs(arrival[0]) == -fs(arrival[1])
            and required[0] == required[1], "E_SLACK", where)
    check_times(text, (arrival[0], required[0], slack), mode, status, where)
    return dict(launch_ns=edges[0][0], capture_ns=edges[1][0], interval_fs=interval,
                slack_ns=slack, status=status)


def readback(log, effective, token, corner, clocks, chains):
    require(log.startswith(f"BEGIN {token}\n") and log.endswith(f"END {token}\n"),
            "E_STALE", "wrong or truncated STA output")
    header, *blocks = log.removesuffix(f"END {token}\n").split("QUERY ")
    require(re.findall("^LIB (.+)$", header, re.M) == [LIBRARY_PREFIX+corner],
            "E_MODEL", "wrong actual library")
    read_clocks(header, clocks)
    require(len(blocks) == 4*len(chains), "E_COVERAGE", f"observed {len(blocks)} queries")
    result = []
    for chain, i, start, end in queries(chains):
        for mode in ("min", "max"):
            line, _, text = blocks[len(result)].partition("\n")
            waiver = chain["waived"] and i == 0
            require(line == f"{start} {end} {mode}" and (text == "MISSING\n") == waiver,
                    "E_COVERAGE", f"expected {start} {end} {mode} waived={waiver}, got {line}")
            point = dict(status="waived") if waiver else observation(text, chain, i, start, end, mode, clocks)
            result.append(dict(chain=chain["key"], stage=i+1, start=start, end=end, mode=mode, **point))
    require(not re.search(r"^(Warning|Error):", log, re.M), "E_STA", "OpenSTA diagnostic")
    read_constraints(effective, clocks, chains)
    return result
