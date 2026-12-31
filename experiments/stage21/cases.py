"""Port identities and behavior come from the existing projects, not the generator."""
from types import SimpleNamespace

from ..axi_lite import loop
from ..axi_lite.replay import TOPS
from ..baselines.runner import interface
from ..example_history import ROOT as HISTORY
from ..mac import oracle as mac
from ..noc import DESIGN, Fabric, GRAPH
from ..noc import oracle as noc
from ..round_robin import oracle as tx
from ..round_robin.__main__ import hierarchy

EXAMPLES = HISTORY / "examples"


def case(top):
    if top == "AxiLoop":
        files = [EXAMPLES / "axi_lite" / f"{name}.xdl" for name in ("AxiLoop", "AxiBridge", "AxiDevice")]
        graph, inputs, outputs = TOPS[top][1], loop.INPUTS, loop.OUTPUTS
        bits, rows = 231, list(loop.vectors())
    elif top == "Fabric":
        files = [DESIGN / (name + ".xdl") for name in GRAPH]
        graph, (inputs, outputs) = GRAPH, Fabric.ports
        bits = 80
        rows = [(r["inputs"], r["after"], r["before"] or dict.fromkeys(outputs, 0)) for r in noc.rows()]
    elif top == "RoundRobinTx":
        files = [EXAMPLES / path.relative_to(tx.HERE).with_suffix(".xdl") for path in tx.SOURCES]
        graph = hierarchy(3)
        inputs, outputs, bits = tx.INPUTS, tx.OUTPUTS, 70
        rows = [(pins, after, before or after) for pins, before, after in tx.vectors(3)]
    elif top == "Mac2":
        files = [EXAMPLES / "mac" / path.with_suffix(".xdl").name for path in mac.SOURCES]
        bits = 96
        graph = {"Mac2": dict(first="Mac1", second="Mac1"), "Mac1": dict(mul="Mul8"), "Mul8": {}}
        inputs, outputs = mac.INPUTS, mac.OUTPUTS
        rows = [(pins, after, before or after) for pins, before, after in mac.chain()]
    else:
        raise ValueError(top)
    spec = SimpleNamespace(SOURCES=files, GRAPH=graph, INPUTS=inputs, OUTPUTS=outputs)
    return spec, interface(spec, rows), bits


def intent(top):
    # Independent of the candidate field lists, views, signatures and expanded Xumi.
    checks = {}

    def pin(dst, width, src):
        checks[f"{top}.{dst}"] = ["input", width, src]

    if top == "AxiLoop":
        for direction, fields in (
            ("device", {"araddr": 32, "arprot": 3, "arvalid": 1, "awaddr": 32,
                        "awprot": 3, "awvalid": 1, "bready": 1, "rready": 1,
                        "wdata": 32, "wstrb": 4, "wvalid": 1}),
            ("bridge", {"arready": 1, "awready": 1, "bresp": 2, "bvalid": 1,
                        "rdata": 32, "rresp": 2, "rvalid": 1, "wready": 1}),
        ):
            for name, width in fields.items():
                sender = "bridge" if direction == "device" else "device"
                pin(f"{direction}.{name}", width, f"{sender}.{name}")
    elif top == "RoundRobinTx":
        pin("a.ready_out", 1, "grant.take_a")
        pin("b.ready_out", 1, "grant.take_b")
        pin("grant.valid_a", 1, "a.valid_out")
        pin("grant.valid_b", 1, "b.valid_out")
        pin("grant.data_a", 8, "a.data_out")
        pin("grant.data_b", 8, "b.data_out")
        pin("grant.sink_ready", 1, "uart.ready_in")
        pin("uart.valid_in", 1, "grant.offer")
        pin("uart.data_in", 8, "grant.payload")
    elif top == "Fabric":
        pin("pair.ready", 1, "core.take_left")
        pin("core.left_valid", 1, "pair.active")
        pin("core.left_data", 12, "pair.packet")
        pin("pair.left_valid", 1, ["bit_at", 0, "offers"])
        pin("pair.right_valid", 1, ["bit_at", 1, "offers"])
        pin("core.right_valid", 1, ["bit_at", 2, "offers"])
        for i, slot in enumerate(("zero", "one", "two")):
            pin(slot + ".ready", 1, ["bit_at", i, "ready"])
        checks["Fabric.local"] = ["bind", 1, ["==", ["slice", 11, 10, "core.packet"], 0]]
    elif top == "Mac2":
        pin("second.act", 8, "first.act_out")
        pin("second.psum", 32, "first.sum_out")
    else:
        raise ValueError(top)
    return dict(top=top, checks=checks)


# Existing explicit sources and the candidate must exhibit the same first differences.
FIRST = {
    "AxiLoop": ("device.awaddr", (3, "after", "rsp_error", 0, 1)),
    "RoundRobinTx": ("a.ready_out", (2, "after", "source_b", 0, 1)),
    "Fabric": ("pair.ready", (2, "after", "taken", 2, 0)),
    "Mac2": ("second.act", (3, "after", "act1", 3, 255)),
}
