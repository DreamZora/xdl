"""Host-only decoder of physical interconnect, independent of the implementation graph."""
from collections import Counter, defaultdict
from functools import cache
import re

from . import cpe, ram


@cache
def connections():
    # This is the original Peppercorn die database. Never read a production
    # route, device.json or switches.bin to decide how a switch is set.
    import chip
    import die

    if chip.DATABASE_VERSION != 1.15:
        raise ValueError("expected Peppercorn database 1.15")

    class Wiring(die.Die):
        def __init__(self):
            super().__init__("1A", 0, 0)
            self.links = {}
            for x in range(-2, die.max_col() + 1):
                for y in range(-2, die.max_row() + 1):
                    if die.is_edge_io(x, y):
                        self.create_io(x, y)
                    if die.is_ram_u(x, y):
                        self.create_ram(x, y)
            self.create_pll()
            self.global_mesh()
            self.misc_connections()

        def create_conn(self, sx, sy, src, dx, dy, dst, delay=None):
            # The same metal can be fed by mutually exclusive hard
            # block modes. Do not import drivers from disabled modes.
            if dst.startswith("CPE.RAM_I") and not src.startswith("RAM.DOA["):
                return
            key = (dx, dy, dst)
            driver = (sx, sy, src)
            if key in self.links and self.links[key] != driver:
                raise ValueError(f"non-unique physical connection: {key}")
            self.links[key] = driver

        @cache
        def populate(self, x, y):
            # Local lookup is enough: Peppercorn describes the incoming
            # wires of each SB, IM and OM in the destination tile.
            if die.is_sb(x, y):
                self.create_sb(x, y)
            if die.is_cpe(x, y):
                self.create_inmux(x, y)
                if die.is_outmux(x, y):
                    self.create_outmux(x, y)

    wiring = Wiring()
    device = chip.CCGM1_DEVICES["CCGM1A1"]
    device.dies["1A"].misc_connections()
    pads = device.get_package_pads("FBGA324")
    return wiring, pads


@cache
def selectors(kind):
    import die

    result = defaultdict(list)
    for mux in die.get_mux_connections_for_type(kind):
        result[mux.dst].append(mux)
    return result


def setting(x, y, name):
    """Convert a mux name into its bitstream field, including shared long drivers."""
    import die

    site = die.get_tile_info(0, x, y)
    bx, by = site.bit_x, site.bit_y
    prefix, suffix = name.split(".", 1)
    if prefix in ("IM", "OM", "CPE", "IOES", "LES", "RES", "BES", "TES"):
        name = f"{prefix}{site.prim_index}.{suffix}"
    elif prefix == "SB_DRIVE" and die.is_cpe(x, y):
        # Long lines cross the 8x8 region boundary. One enable lives
        # on the opposite end of a four-pitch pair.
        direction = int(name[-1])
        if direction == 1 and site.tile_x < 4:
            bx += 2
            name = name[:-1] + "3"
        elif direction == 3 and site.tile_x >= 4:
            bx -= 2
            name = name[:-1] + "1"
        elif direction == 2 and site.tile_y < 4:
            by += 2
            name = name[:-1] + "4"
        elif direction == 4 and site.tile_y >= 4:
            by -= 2
            name = name[:-1] + "2"
    return (bx, by), name


class Replay:
    def __init__(self, text, pins):
        self.global_config = {}
        self.tiles = {}
        self.rams = {}
        self.init = {}
        self._parse(text)
        self.lines = []
        self.counts = Counter()
        self.drivers = {}
        self.requests = {}
        self.used = {}
        self.wiring, self.pads = connections()
        self.pins = pins
        self.sites = []

    def _parse(self, text):
        lines = iter(text.splitlines())
        if next(lines) != ".device CCGM1A1":
            raise ValueError("image is not CCGM1A1")
        target = None
        for line in lines:
            parts = line.split()
            if not parts:
                continue
            if parts == [".config", "0"]:
                target = self.global_config
            elif parts[0] in (".bram", ".tile", ".bram_init"):
                verb, die, x, y = parts
                loc = int(x), int(y)
                if die != "0":
                    raise ValueError("unexpected die")
                if verb == ".bram_init":
                    if loc in self.init:
                        raise ValueError(f"repeated RAM initialization {loc}")
                    self.init[loc] = bytes.fromhex(" ".join(next(lines) for _ in range(128)))
                    target = None
                    continue
                dest = self.tiles if verb == ".tile" else self.rams
                if loc in dest:
                    raise ValueError(f"repeated {verb} {loc}")
                target = dest[loc] = {}
            else:
                key, bits = parts
                if target is None or key in target or not re.fullmatch(r"[01]+", bits):
                    raise ValueError(f"invalid configuration: {line}")
                target[key] = int(bits, 2)

    def drive(self, key, expr):
        if key in self.drivers:
            raise ValueError(f"multiple drivers at {key}")
        self.drivers[key] = expr

    def signal(self, key):
        # Defer resolving feedback until every RAM, CPE and pad exists.
        if key not in self.requests:
            wire = f"w_{len(self.requests)}"
            self.lines.append(f"wire {wire};")
            self.requests[key] = wire
        return self.requests[key]

    def _origin(self, key):
        import die

        x, y, port = key
        self.wiring.populate(x, y)
        if key in self.wiring.links:
            return self.wiring.links[key], False

        def value(name):
            loc, field = setting(x, y, name)
            return self.tiles.get(loc, {}).get(field, 0)

        # RAM_O taps a CPE output before the RAM_I input override.
        if port in ("CPE.RAM_O1", "CPE.RAM_O2"):
            if not value(f"CPE.C_RAM_O{port[-1]}"):
                raise ValueError(f"disabled bridge at {key}")
            return (x, y, f"CPE.OUT{port[-1]}_int"), False
        if port in ("CPE.OUT1", "CPE.OUT2") and value(f"CPE.C_RAM_I{port[-1]}"):
            return (x, y, f"CPE.RAM_I{port[-1]}"), False
        if port == "CPE.DIN2_int":
            if value("CPE.C_BR"):
                raise ValueError(f"unsupported bridge mux at {key}")
            return (x, y, f"CPE.COMBOUT{1+value('CPE.C_2D_IN')}_int"), False
        choices = []
        for mux in selectors(die.get_tile_type(x, y)).get(port, ()):
            if mux.visible and value(mux.name) != mux.value:
                continue
            if not mux.visible and mux.bits and not port.startswith("SB_SML."):
                raise ValueError(f"unsupported implicit mux: {key}")
            src = x, y, mux.src
            # A virtual clock or die-to-die input exists only on the
            # corresponding edge. Interior channels have fixed metal.
            if mux.src.endswith(("_CLK", "_D2D", "_IO")) and src not in self.wiring.links:
                continue
            choices.append((src, mux.invert))
        if len(choices) != 1:
            raise ValueError(f"{key}: expected one selected driver, got {choices}")
        return choices[0]

    def trace(self, key):
        pending = []
        path = set()
        node = key
        while node not in self.drivers and node not in self.used:
            if node in path:
                raise ValueError(f"routing cycle from {key}: {node}")
            path.add(node)
            source, invert = self._origin(node)
            pending.append((node, invert))
            node = source
        if node in self.drivers:
            signal, polarity = self.drivers[node], False
        else:
            signal, polarity = self.used[node]
        for wire, invert in reversed(pending):
            polarity ^= invert
            self.used[wire] = signal, polarity
        if polarity:
            raise ValueError(f"unexpected inversion on {key} from {signal}")
        return signal

    def ports(self):
        import die

        pads = {loc: name for name, loc in self.pins.items()}
        if len(pads) != len(self.pins):
            raise ValueError("repeated pad")
        ports = defaultdict(dict)
        active = set()
        banks = set()
        reference = self.global_config.get("CLKIN.REF0", 0)
        self.clock = None
        for index, pad in enumerate(self.pads):
            x, y = pad.x, pad.y
            settings = self.tiles.get(die.get_bitstream_tile(x, y), {})
            gpio = {k[5:]: v for k, v in settings.items() if k.startswith("GPIO.") and v}
            if not gpio:
                continue
            if pad.name not in pads:
                raise ValueError(f"unexpected active pad {pad.name}")
            active.add(pad.name)
            bank = die.get_io_name(x, y).bank
            banks.add("GPIO.BANK_" + ("CFG" if bank == "S3" else bank))
            name = pads[pad.name]
            match = re.fullmatch(r"([A-Za-z_]\w*)(?:\[(\d+)\])?", name)
            if not match:
                raise ValueError(f"invalid port: {name}")
            wire = f"pad_{index}"
            if gpio == {"INPUT_ENABLE": 1, "DELAY_IBF": 1}:
                direction = "input"
                self.lines.append(f"wire {wire}; CPE_IBUF ib{index}(.I({name}), .Y({wire}));")
                for i in (1, 2):
                    self.drive((x, y, f"IOSEL.IN{i}"), wire)
                if pad.flags == reference + 1:
                    self.clock = name
            elif gpio == {"SLEW": 1, "OUT_SIGNAL": 1, "OE_ENABLE": 1, "DELAY_OBF": 1}:
                direction = "output"
                source = self.signal((x, y, "IOSEL.OUT1"))
                self.lines.append(f"CPE_OBUF ob{index}(.A({source}), .O({name}));")
            else:
                raise ValueError(f"{pad.name}: unsupported GPIO mode {gpio}")
            self.counts[direction] += 1
            ports[match[1]][int(match[2]) if match[2] else None] = direction
        if active != pads.keys() or self.clock is None:
            raise ValueError(f"pin mismatch: {active ^ pads.keys()}, clock={self.clock}")
        wanted = {k: 1 for k in banks | {"GLBOUT.GLB0_EN"}}
        if reference:
            wanted["CLKIN.REF0"] = reference
        if self.global_config != wanted:
            raise ValueError(f"unsupported global configuration {self.global_config} vs {wanted}")
        self.counts["input"] -= 1
        self.counts["clock"] += 1
        pll = die.PLL_X_POS, die.PLL_Y_POS
        source = self.signal((*pll, f"CLKIN.CLK{reference}"))
        self.lines.extend(["wire clk_ref, global_clock;",
                           f"CLKIN #(.REF0({reference})) ext(.CLK{reference}({source}), .CLK_REF0(clk_ref));",
                           "GLBOUT #(.GLB0_EN(1)) global_out(.CLK_REF_OUT0(clk_ref), .GLB0(global_clock));"])
        self.drive((*pll, "GLBOUT.GLB0"), "global_clock")
        declarations = []
        for port, bits in ports.items():
            direction, = set(bits.values())
            if bits.keys() == {None}:
                width = ""
            elif bits.keys() == set(range(len(bits))):
                width = f"[{len(bits)-1}:0] "
            else:
                raise ValueError(f"noncontiguous bus {port}")
            declarations.append(f"{direction} {width}{port}")
        return ", ".join(declarations)

    def recover(self, name):
        if not re.fullmatch(r"[A-Za-z_]\w*", name):
            raise ValueError("invalid top name")
        ports = self.ports()
        ram.recover(self)
        self.counts["ram_hold_2048x10"] = len(self.rams)
        cpe.recover(self)
        for key, wire in self.requests.items():
            source = self.trace(key)
            if key[2] in ("CPE.CLK", "RAM.CLOCK1") and source != "global_clock":
                raise ValueError(f"clock from {source} at {key}")
            self.lines.append(f"assign {wire} = {source};")
        return "\n".join([f"module {name}({ports});", *self.lines, "endmodule", ""])
