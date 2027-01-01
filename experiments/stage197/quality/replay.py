"""Trace active sinks in either CCGM1A1 image without a place/route netlist."""
import os
from pathlib import Path
import re
import shutil
import sys

from experiments.stage181.native import check, connect, cpe, ram
from experiments.stage197.reference import CASES, require


class Image(connect.Replay):
    """Follow the physical choices in die.py; emit only the trees actually reached."""

    def fields(self, x, y):
        loc, prefix = connect.setting(x, y, "CPE.")
        return {k[len(prefix):]: v for k, v in self.tiles.get(loc, {}).items() if k.startswith(prefix)}

    def memory(self):
        # A single TDP half can occupy either lane. The physical configuration
        # alternates five bytes per lane; do not concatenate the first 2560 bytes.
        self.counts["ram"] = len(self.rams)
        for loc, cfg in self.rams.items():
            h, = [h for h in range(2) if cfg.get(f"RAM_cfg_input_config_a{h}")]
            mode = {key.replace("a0", f"a{h}").replace("b0", f"b{h}"): val
                    for key, val in ram._MODE.items()}
            # Port B is disabled: its write mode has no observable effect.
            inactive = f"RAM_cfg_b{h}_writemode"
            require(cfg == mode or cfg == mode | {inactive: 1}, ("unsupported RAM", loc, cfg))
            data = self.init[loc]
            other = 5 * (1 - h)
            require(len(data) == 5120 and not any(any(data[i:i+5]) for i in range(other, 5120, 10)),
                    "inactive RAM lane")
            if h:
                data = b"".join(data[i+5:i+10] + data[i:i+5] for i in range(0, 5120, 10))
            x, y = 33 + loc[0] * 32, 1 + loc[1] * 16
            self.bram = f"bram_{x}_{y}"
            self.lines.append(f"wire [19:0] {self.bram}_q;")
            for i in range(10):
                self.drive((x, y, f"RAM.DOA[{20*h+i}]"), f"{self.bram}_q[{i}]")
            # Translate the 181 model's lane-local port indices to die indices.
            class Lane:
                lines = self.lines

                def signal(_, key):
                    col, row, port = key
                    m = re.fullmatch(r"RAM\.(DIA|WEA|ENA|GLWEA)\[(\d+)\]", port)
                    if m:
                        stride = 20 if m[1] in ("DIA", "WEA") else 2
                        port = f"RAM.{m[1]}[{int(m[2]) + h * stride}]"
                    return self.signal((col, row, port.replace("ADDRA0", f"ADDRA{h}")))

            ram._instance(Lane(), x, y, self.bram, data)

    def lut_inputs(self, x, y, half, left, right, root):
        f = self.fields(x, y)
        args = []
        for i in range(4):
            branch, pin = divmod(i, 2)
            if not (cpe._uses(root, branch) and cpe._uses((left, right)[branch], pin)):
                args.append("1'bx")
                continue
            number = i + (1 if half == 2 else 5)
            port = f"IN{number}_int"
            if pin and f.get(f"C_I{number // 2}"):
                port = {2: "PINY1", 4: "CINX", 6: "PINY1", 8: "PINX"}[number]
            args.append(self.signal((x, y, "CPE." + port)))
        return args

    def tree(self, x, y, half, wire):
        f = self.fields(x, y)
        function = f.get("C_FUNCTION", 0)
        require(function in (0, 5, 7), ("unsupported LUT function", x, y, function))
        self.counts["trees"] += 1
        tail = f.get("INIT_L20", 0)
        cols = ("00", "01", "10") if half == 2 else ("02", "03", "11")
        a, b, root = (f.get("INIT_L" + i, 0) for i in cols)
        pins = self.lut_inputs(x, y, half, a, b, root)
        if half == 1 and not cpe._uses(tail, 1):
            pins = ["1'bx"] * 4
        upper = self.signal((x, y, "CPE.COMBOUT2_int")) if half == 1 and cpe._uses(tail, 0) else "1'bx"
        carry = "1'bx"
        if half == 1 and function:
            carry = self.signal((x, y, "CPE.CINX" if f.get("C_HORIZ") else "CPE.CINY1"))
        self.lines.append(
            f"CPE_L2T4 #(.INIT_L00(4'h{a:x}), .INIT_L01(4'h{b:x}), .INIT_L10(4'h{root:x}), "
            f".INIT_L20(4'h{tail:x}), .L2T4_UPPER(1'b{int(half == 2)}), .C_FUNCTION(3'd{function})) "
            f"lut_{wire}(.IN1({pins[0]}), .IN2({pins[1]}), .IN3({pins[2]}), .IN4({pins[3]}), "
            f".COMBIN({upper}), .CINY1({carry}), .OUT({wire}));")

    def adder(self, x, y, mode):
        f = self.fields(x, y)
        tables = [f.get(f"INIT_L0{i}", 0) for i in range(4)]
        pins = self.lut_inputs(x, y, 2, *tables[:2], 6)
        if mode == 2:
            pins += self.lut_inputs(x, y, 1, *tables[2:], 6)
        name = f"add_{x}_{y}"
        outputs = [("COMBOUT1_int", "OUT1"), ("COUTY1", "COUTY1")]
        outputs.append(("COMBOUT2_int", "OUT2") if mode == 2 else ("CPOUT2_int", "CPOUT2"))
        ports = [f".IN{i+1}({pin})" for i, pin in enumerate(pins)]
        ports.append(f".CINY1({self.signal((x, y, 'CPE.CINY1'))})")
        for port, alias in outputs:
            wire = f"{name}_{alias}"
            self.drive((x, y, "CPE." + port), wire)
            self.lines.append(f"wire {wire};")
            ports.append(f".{alias}({wire})")
        values = ", ".join(f".INIT_L0{i}(4'h{t:x})" for i, t in enumerate(tables))
        model = "CPE_ADDF2" if mode == 2 else "CPE_ADDF"
        self.lines.append(f"{model} #({values}) {name}({', '.join(ports)});")
        self.counts[model] += 1

    def register(self, x, y, half, wire):
        f = self.fields(x, y)
        clk = f.get("C_CPE_CLK")
        require(clk in (1, 2) and not any(f.get(field) for field in ("C_CLKSEL", "C_ENSEL", "C_L_D"))
                and all(f.get(field) == 3 for field in ("C_CPE_EN", "C_CPE_RES", "C_CPE_SET")),
                ("unsupported FF mode", x, y, f))
        data = self.signal((x, y, f"CPE.DIN{half}_int"))
        clock = self.signal((x, y, "CPE.CLK"))
        self.lines.append(
            f"CPE_FF #(.C_CPE_CLK(2'd{clk}), .C_CPE_EN(2'd3), .C_CPE_SET(2'd3), .C_CPE_RES(2'd3), "
            f".FF_INIT(2'd{f.get('FF_INIT', 0)})) ff_{wire}(.DIN({data}), .CLK({clock}), .DOUT({wire}));")
        self.counts["ff"] += 1

    def trace(self, key):
        """Resolve inverting fabric paths up to the first active primitive."""
        import die
        node, path, parity = key, set(), False
        while node not in self.drivers:
            require(node not in path, ("routing cycle", key, node))
            path.add(node)
            x, y, port = node
            if port.startswith("CPE."):
                if port in ("CPE.PINX", "CPE.CINX", "CPE.PINY1", "CPE.CINY1", "CPE.PINY2", "CPE.CINY2"):
                    self.wiring.create_cpe(x, y)
                function = self.fields(x, y).get("C_FUNCTION", 0)
                if function in (1, 2) and port in ("CPE.COUTY1", "CPE.CPOUT2_int",
                                                   "CPE.COMBOUT1_int", "CPE.COMBOUT2_int"):
                    self.adder(x, y, function)
                    require(node in self.drivers, ("adder output", node))
                    break
                terminal = re.fullmatch(r"CPE\.(COMBOUT|DOUT)([12])_int", port)
                if terminal:
                    wire = f"cell_{len(self.drivers)}"
                    self.drive(node, wire)
                    self.lines.append(f"wire {wire};")
                    emit = self.register if terminal[1] == "DOUT" else self.tree
                    emit(x, y, int(terminal[2]), wire)
                    break
                if port == "CPE.DIN2_int" and self.fields(x, y).get("C_BR"):
                    node = x, y, "CPE.MUXOUT_int"
                    continue
                if port == "CPE.MUXOUT_int":
                    require(die.is_cpe(x, y) and self.fields(x, y).get("C_BR"), ("unbound bridge", node))
                    self.counts["bridge_paths"] += 1
            node, invert = self._origin(node)
            parity ^= invert
        self.used.update(dict.fromkeys(path))
        source = self.drivers[node]
        if key[2] in ("CPE.CLK", "RAM.CLOCK1"):
            require(source == "global_clock", ("clock source", key, source))
            inverted = key[2] == "CPE.CLK" and self.fields(*key[:2])["C_CPE_CLK"] == 1
            require(parity == inverted, ("incorrect clock edge", key))
        return ("~" if parity else "") + source

    def recover(self, top):
        # Die.create_cpe links neighbours inside the core only. The first
        # row/column get C/P inputs through separately wired edge selectors.
        self.wiring.edge_select()
        ports = self.ports()
        self.memory()
        # trace may activate another CPE, queuing additional terminal requests.
        resolved = set()
        while len(self.requests) > len(resolved):
            for key in list(self.requests):
                if key not in resolved:
                    self.lines.append(f"assign {self.requests[key]} = {self.trace(key)};")
                    resolved.add(key)
        return "\n".join([f"module {top}({ports});", *self.lines, "endmodule", ""])


def decode(image, pins, design, out, *, reject=None, sources=check.HERE.parent):
    """No production metadata, netlist, layout or device data enters this checker."""
    out.mkdir()
    gm = Path(os.environ["XUMI_GM_ROOT"]).resolve(strict=True)
    if str(gm / "gatemate") not in sys.path:
        sys.path.insert(0, str(gm / "gatemate"))
    shutil.copyfile(image, out / "input.bit")
    check.reference([gm / "bin/gmunpack", "input.bit", "decoded.txt"], out)
    view = Image((out / "decoded.txt").read_text(), check.signature(pins))
    _, payloads = check.unpack(out / "input.bit")
    require(view.init == payloads and view.rams.keys() == payloads.keys(), "RAM frames differ")
    source = view.recover(design)
    (out / "replay.v").write_text(source)
    bench = (sources / f"{design}_tb.v").read_text()
    flags = []
    if CASES[design]["brams"]:
        bench = bench.replace(r"dut.\cells.0.0 ", f"dut.{view.bram}")
        flags.append("-DMAPPED")
    (out / "bench.v").write_text(bench)
    check.reference(["/usr/bin/iverilog", "-g2012", *flags, "-s", "bench", "-o", "model.vvp",
                     check.MODEL, gm / "cpesim.v", "replay.v", "bench.v"], out)
    log = check.reference(["/usr/bin/vvp", "-N", "model.vvp"], out, fail=reject is not None)
    (out / "model.vvp").unlink()
    require(reject in log if reject else log.splitlines()[0] == f"PASS samples={CASES[design]['samples']}",
            log[:500])
    require(view.clock == "clk" and view.counts["ram"] == CASES[design]["brams"]
            and view.counts["ff"] == CASES[design]["flops"], ("resource mismatch", view.counts))
    edge = sorted(key for key in view.used if key[2].startswith(("BES.CPE_", "LES.CPE_")))
    # Count configured CPE slots, not logical functions. Bridges, pass-throughs
    # and multiple functions sharing a slot must use the same physical basis.
    slots = {(tile, key[:4]) for tile, fields in view.tiles.items()
             for key, value in fields.items() if value and re.match(r"CPE[1-4]\.", key)}
    return dict(result=log.splitlines()[0], clock=view.clock, counts=view.counts, pins=len(view.pins),
                edge_inputs=edge, cpe_slots=len(slots),
                terminals=len(view.requests), reached_wires=len(view.used), routing="independent")
