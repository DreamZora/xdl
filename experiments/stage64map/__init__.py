"""Physical boundaries of the BufferedMeter SG13G2 fixture."""
from collections import Counter
from pathlib import Path

from extensions.ihp.sg13g2.engine.dual.inventory import GATES
from extensions.ihp.sg13g2.engine.timing.sg13g2 import LIBRARIES, REGISTER
from xumi_tools.coverage import decode, require
from ..stage7d.measure import digest


HERE = Path(__file__).resolve().parent
TOP = "BufferedMeter"
DFF = REGISTER["cell"]
# Each counter bit is directly visible. Interior synchronizer outputs are not.
STATE = {
    "tx": {"accepted": (3, "sent"), "queue.count": (2, "queued"),
           "link.req": (1, None), "link.confirmed": (1, None), "link.xumi$confirmed$meta": (1, None)},
    "rx": {"delivered": (3, "received"), "link.ack": (1, None),
           "link.arrived": (1, None), "link.xumi$arrived$meta": (1, None)},
}


def boundary(module, resources):
    """Recover physical names from STA, check against independent domain/port expectations."""
    cells = module["cells"]
    scopes = {k: c["connections"] for k, c in cells.items() if c["type"] == "$scopeinfo"}
    require(scopes == {"queue": {}, "link": {}}, "unexpected hierarchy markers")
    counts = Counter(c["type"] for c in cells.values() if c["type"] != "$scopeinfo")
    require(counts == resources["cells"] and counts.keys() <= GATES.keys() | {DFF}
            and not module.get("memories"), "unexpected or unmodeled cell")
    aliases = {}
    for name, rows in resources["aliases"].items():
        row, = rows
        label = row["signal"]
        require(label not in aliases, "duplicate state alias")
        aliases[label] = name
    links, registers, clears = [], {}, {}
    for domain, states in STATE.items():
        for state, (width, output) in states.items():
            bits = module["netnames"][state]["bits"]
            require(len(bits) == width, f"wrong physical width: {state}")
            for i in range(width):
                signal = f"{TOP}.{state}[{i}]"
                require(signal in aliases, f"missing state {signal}")
                name = aliases[signal]
                row = cells[name]
                require(row["type"] == DFF and row["connections"]["RESET_B"] == ["1"]
                        and row["connections"]["Q"] == [bits[i]], f"wrong register or pins at {name}")
                registers[name] = domain + "_clk"
                clears[name] = domain + "_rst"
                links.append([registers[name], name+".CLK"])
                if output:
                    links.append([name+".Q", f"{output}[{i}]"])
    require(len(registers) == counts[DFF] == len(aliases) == 14
            and registers == resources["registers"] and clears == resources["sync_controls"],
            "wrong states or controls")
    return links, aliases


def delivery(path):
    report = decode((path/"report.json").read_bytes())
    require(report["format"] == "xumi-dual-v1" and report["top"] == TOP
            and report["liberty"] == LIBRARIES and report["checks"]["ram"] == "absent",
            "unexpected dual-clock mapping")
    files = {k: digest(path/k) for k in ("cells.json", "mapped.v")}
    require(all(report["artifacts"][k] == v for k, v in files.items()), "stale mapping")
    design = decode((path/"cells.json").read_bytes())
    resources = report["resources"]
    links, aliases = boundary(design["modules"][TOP], resources)
    counts = {**resources["cells"], "$scopeinfo": 2}
    return design, dict(files=files, cells=counts, links=links, aliases=aliases)
