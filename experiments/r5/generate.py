"""Replace only the MCU interconnect. Keep the three original leaf interfaces."""
from string import Template

from ..interconnect.generate import EXAMPLES, FORWARD, REVERSE, leaf_routes, ports

AHB = EXAMPLES / "ahb"
REQUEST = dict(htrans=2, hsize=3, haddr=32, hwrite=1, hwdata=32, hprot=4, hburst=3, hmastlock=1)
RESPONSE = dict(hready=1, hresp=1, hrdata=32)
LEAVES = range(3)


def fabric(fast=False):
    spec = [("", "in", REQUEST), ("", "out", RESPONSE)]
    for i in LEAVES:
        spec.extend([(f"s{i}_", "out", FORWARD), (f"s{i}_", "in", REVERSE)])
    mux, drivers = leaf_routes(LEAVES)
    template = Template((AHB / "AhbFabric.xdl.in").read_text())
    return template.substitute(ports=ports(spec), mux="\n".join(mux), fast=int(fast),
                               drivers="\n".join(drivers))
