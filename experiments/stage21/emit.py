"""Print one isolated interface candidate as a plain Xumi top module."""
import argparse
from pathlib import Path

from xumi_tools.topology import Layout

from .groups import End, Link, Shape, expand, render

HERE = Path(__file__).resolve().parent
AXI = Shape("Lite", dict(awvalid="bit", awaddr="uint[32]", awprot="uint[3]",
                         wvalid="bit", wdata="uint[32]", wstrb="uint[4]", bready="bit",
                         arvalid="bit", araddr="uint[32]", arprot="uint[3]", rready="bit"),
            dict(awready="bit", wready="bit", bvalid="bit", bresp="uint[2]", arready="bit",
                 rvalid="bit", rresp="uint[2]", rdata="uint[32]"))
PAIR = Shape("Pair", dict(activation="uint[8]", partial="uint[32]"), {})


def stream(width):
    if type(width) is not int or width < 1:
        raise ValueError("expected a static positive stream width")
    return Shape("Stream", dict(valid="bit", data=f"uint[{width}]"), dict(ready="bit"))


def queue_to_grant(site):
    return Link(stream(8),
                End(site, dict(valid="valid_out", data="data_out", ready="ready_out")),
                End("grant", dict(valid="valid_" + site, data="data_" + site, ready="take_" + site)))


LINKS = {
    "AxiLoop": [Link(AXI, End("bridge"), End("device"))],
    "RoundRobinTx": [
        queue_to_grant("a"), queue_to_grant("b"),
        Link(stream(8), End("grant", dict(valid="offer", data="payload", ready="sink_ready")),
             End("uart", dict(valid="valid_in", data="data_in", ready="ready_in"))),
    ],
    "Fabric": [
        Link(stream(12), End("pair", dict(valid="active", data="packet", ready="ready")),
             End("core", dict(valid="left_valid", data="left_data", ready="take_left"))),
    ],
    "Mac2": [
        Link(PAIR, End("first", dict(activation="act_out", partial="sum_out")),
             End("second", dict(activation="act", partial="psum"))),
    ],
}


def template(top, *, order="lsb"):
    text = (HERE / "templates" / (top + ".xum.in")).read_text()
    if top == "Fabric":
        bits = Layout((1, 2), first=order)
        for name in ("offers", "ready"):
            for i, (row, col) in enumerate(((0, 0), (1, 0), (1, 1))):
                text = text.replace(f"@{name}{i}", bits.at(name, row, col))
        text = text.replace("@destination", Layout((1,), width=2, offset=10).at("core.packet", 0, 0))
    return text


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("top", choices=LINKS)
    name = cli.parse_args().top
    print(render(template(name), expand(LINKS[name])), end="")
