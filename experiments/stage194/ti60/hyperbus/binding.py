"""Match the board request to U14 net names, the actual F225 package and an independent pin list."""
from copy import deepcopy
from pathlib import Path
import re
import tomllib

from experiments.stage194.targets.common import Audit, check
from experiments.stage194.targets.titanium import PART
from ..ballmap import PINOUT, observe

SCHEMATIC = "https://www.efinixinc.com/docs/ti60f225-dev-board-schematics-v1.4.pdf#page=11"
GUIDE = "https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.6.pdf#page=7"
PLATFORM = "litex_boards/platforms/efinix_ti60_f225_dev_kit.py"

# U14 signal -> U5 terminal suffix and byte group. A8 carries CS#, not RWDS0's complement.
CONTROL = {"ck": "P_06", "ck_n": "N_06", "cs_n": "N_07_CLK4_N", "reset_n": "N_00"}
DQ_PAIRS = (1, 3, 4, 5, 11, 12, 13, 14)
STROBES = ("P_07_CLK4_P", "P_10_CLK7_P")
DIRECTIONS = dict.fromkeys(CONTROL, "out") | {"dq": "inout", "rwds": "inout"}


def board_roles():
    for signal, suffix in CONTROL.items():
        yield signal, suffix, 0
    for pair, number in enumerate(DQ_PAIRS):
        for polarity, leg in enumerate("PN"):
            yield f"dq[{2*pair+polarity}]", f"{leg}_{number:02d}", pair // 4
    for i, suffix in enumerate(STROBES):
        yield f"rwds[{i}]", suffix, i


def validate(board, balls, reserved=()):
    check("part", board["part"], PART)
    check("package", board["package"], "FBGA225")
    check("clock", board["clock"], "differential")
    check("standard", board["standard"], "1.8_V_LVCMOS")
    for bank in ("BANK2A", "BANK2B"):
        check(bank+" mV", board["vccio_mv"][bank], 1800)
    check("directions", board["direction"], DIRECTIONS)
    pins = board["pins"]
    check("CK#", pins.get("ck_n"), "A7")
    check("signals", sorted(pins), sorted(DIRECTIONS))
    check("DQ width", len(pins["dq"]), 16)
    check("RWDS width", len(pins["rwds"]), 2)
    assignments = {key: pins[key] for key in CONTROL}
    for bus in ("dq", "rwds"):
        assignments.update({f"{bus}[{i}]": pin for i, pin in enumerate(pins[bus])})
    used = set(reserved)
    groups = {"T0": [], "T1": []}
    for name, suffix, byte in board_roles():
        pin = assignments[name]
        check("conflict", pin if pin in used else None, None)
        used.add(pin)
        region = f"T{byte}"
        expected = ["GPIOT_"+suffix, ("BANK2A", "BANK2B")[byte], region, None]
        check(name, balls.get(pin), expected)
        groups[region].append(name)
    check("clock regions", [len(group) for group in groups.values()], [13, 9])
    return groups


def cross_check(audit, board, balls):
    # Read the pinned source as text only. Its platform is C3, not our C4 timing target.
    text = audit.read("litex", PLATFORM)
    part, = re.findall(r'EfinixPlatform\.__init__\(self, "([^"]+)"', text)
    audit.reject("part", "Ti60F225C3", validate, board | {"part": part}, balls)
    block = text.split('("hyperram", 0,')[1].split("\n    ),")[0]
    items = re.findall(r'Subsignal\("(\w+)",\s*Pins\(([^)]*)\),\s*IOStandard\("([^"]+)"\)\)', block)
    roles = {"clk_p": "ck", "clk_n": "ck_n", "cs_n": "cs_n", "rst_n": "reset_n",
             "dq": "dq", "rwds": "rwds"}
    check("LiteX roles", sorted(k for k, _, _ in items), sorted(roles))
    for key, raw, standard in items:
        check("LiteX "+key+" standard", standard, "1.8_V_LVCMOS")
        values = [v for words in re.findall(r'"([^"]+)"', raw) for v in words.split()]
        ours = board["pins"][roles[key]]
        check("LiteX "+key, values, ours if isinstance(ours, list) else [ours])
    return part


def review():
    tables = observe()
    balls, other = tables["F225"], tables["F256"]
    board = tomllib.loads(Path(__file__).with_name("board.toml").read_text())
    audit = Audit()
    groups = validate(board, balls)
    upstream = cross_check(audit, board, balls)
    check("F256 CK", other["B7"], balls["B7"])
    check("F256 CK#", other["C7"], balls["A7"])
    check("F256 A7", other["A7"], ["GPIOT_N_08_CLK5_N", "BANK2A", "T0", None])
    audit.reject("ck_n", other["A7"], validate, board, {**balls, "A7": other["A7"]})
    audit.reject("ck_n", None, validate, board, {k: v for k, v in balls.items() if k != "A7"})
    audit.reject("conflict", "C10", validate, board, balls, ("C10",))
    for field, value in (("package", "FBGA256"), ("standard", "1.5_V_LVCMOS"), ("clock", "single")):
        audit.reject(field, value, validate, board | {field: value}, balls)
    for bank in ("BANK2A", "BANK2B"):
        audit.reject(bank+" mV", 1500, validate, board | {"vccio_mv": board["vccio_mv"] | {bank: 1500}}, balls)
    for role, direction in (("dq", "out"), ("rwds", "in"), ("reset_n", "in")):
        wrong = board["direction"] | {role: direction}
        audit.reject("directions", wrong, validate, board | {"direction": wrong}, balls)
    pins = board["pins"]
    for edit, field, actual in (
        ({k: v for k, v in pins.items() if k != "ck_n"}, "CK#", None),
        (pins | {"ck": "A7", "ck_n": "B7"}, "CK#", "B7"),
        (pins | {"reset_n": "A8", "cs_n": "D5"}, "cs_n", balls["D5"]),
        (pins | {"dq": pins["dq"][:-1]}, "DQ width", 15),
        (pins | {"rwds": pins["rwds"][:1]}, "RWDS width", 1),
        (pins | {"rwds": ["B8", "B8"]}, "conflict", "B8"),
        (pins | {"rwds": ["C8", "B8"]}, "rwds[0]", balls["C8"]),
    ):
        audit.reject(field, actual, validate, board | {"pins": edit}, balls)
    for second in (1, 8):
        changed = deepcopy(pins)
        dq = changed["dq"]
        dq[0], dq[second] = dq[second], dq[0]
        audit.reject("dq[0]", balls[dq[0]], validate, board | {"pins": changed}, balls)
    check("restored", validate(board, balls), groups)
    return dict(part=PART, pins=pins, regions=groups, direction=DIRECTIONS, checked=sum(map(len, groups.values())),
                upstream_part=upstream, sources=[SCHEMATIC, GUIDE, PINOUT, *audit.inputs],
                rejected=audit.rejections, restored=True)
