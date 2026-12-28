"""Keep optional delay components distinct from the setup timing obligation."""
from collections import Counter
from decimal import Decimal
import os
from pathlib import Path

from extensions.ice40.ram import arcs
from . import digest, require


def pad_arcs():
    """Use only the combinational 1-bit input/output modes validated by walk()."""
    path = Path(os.environ["XDL_ICE_ROOT"])/"share/fpga-icestorm/chipdb/timings_hx1k.txt"
    require(digest(path) == arcs.DATABASE, "different device table")
    text = path.read_text()
    entries = {}
    for kind, pairs in {"IO_PAD": ["PACKAGEPIN/DOUT", "DIN/PACKAGEPIN"],
                        "PRE_IO": ["PADIN/DIN0", "DOUT0/PADOUT"]}.items():
        body = text.split(f"CELL {kind}\n")[1].split("\nCELL ")[0]
        for pair in pairs:
            a, b = pair.split("/")
            delays, = [r[3:] for r in map(str.split, body.splitlines()) if r[:3] == ["IOPATH", a, b]]
            require(len(delays) == 2, "missing rise/fall")
            entries[kind+"/"+pair] = [s.split(":")[-1] for s in delays]
    return entries


def qualify(result, periods):
    """Use timing tables as component estimates only. No external timing claim."""
    entries = pad_arcs()
    cq = Decimal(result["lc_delays_max_corner_ps"]["CLK/O"])
    recovery = Decimal(result["lc_checks_max_corner_ps"]["RECOVERY"]["SR"]["negedge"])
    release, roles = [], Counter()
    for row in result["paths"]:
        kind, launch, capture = row["class"], row["launch"], row["capture"]
        if kind == "async_sr" and launch == capture == "sample_clk":
            # Active-high local SR on ICESTORM_LC. The synchronizer's second
            # stage releases the consumers on a routed net via one global buffer.
            steps = row["steps"]
            require(len(steps) == 3 and steps[1][0].endswith("/GLOBAL_BUFFER_OUTPUT")
                    and row["end"].endswith("/SR"), "unexpected release path")
            delay = cq + sum(ps for _, ps in steps) + recovery
            release.append(delay)
            row["recovery_delay_ps"] = str(delay)
            row["recovery_margin_ps"] = str(periods["sample_clk"] - delay)
        if kind == "cross":
            slot = row["start"].startswith("samples$slots[")
            role = "payload" if slot else f"{launch}_control"
            roles[role] += 1
            row["cdc_role"] = role
        if kind == "output" and row["start"].startswith("samples$slots["):
            roles["payload_to_pad"] += 1
    require(len(release) == 18 and roles["payload_to_pad"] == 52
            and roles["log_clk_control"] == roles["sample_clk_control"] == 4, "changed crossing or reset")
    return dict(crossings_and_outputs=dict(roles), pad_components_max_ps=entries, release_paths=len(release),
                release_margin_min_ps=str(periods["sample_clk"]-max(release)),
                release_negative=sum(v > periods["sample_clk"] for v in release))
