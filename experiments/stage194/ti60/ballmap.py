"""Join package facts from Ti60 Pinout v1.1 to the board guide, not to a C3 example."""
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import subprocess
import tomllib
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from experiments.stage194.targets.common import Audit, check

PINOUT = "https://www.efinixinc.com/docs/ti60_pinout-v1.1.xlsx"
HERE = Path(__file__).resolve().parent


def observe():
    # The device provider distributes the pin list as a workbook. Never extract
    # paths, evaluate formulas, follow hyperlinks or retain the original file.
    data = subprocess.check_output(["curl", "-q", "-fsS", "--proto", "=https",
                                    "--max-time", "60", "--retry", "2", "--max-filesize",
                                    "1000000", PINOUT])
    with ZipFile(BytesIO(data)) as archive:
        def xml(name):
            entry = archive.getinfo("xl/" + name)
            if entry.file_size > 1_000_000:
                raise ValueError(name)
            return ET.fromstring(archive.read(entry))

        strings = ["".join(item.itertext()) for item in xml("sharedStrings.xml")]
        sheets = {node.get("name"): node.get("{http://schemas.openxmlformats.org/officeDocument/"
                                              "2006/relationships}id")
                  for node in xml("workbook.xml").findall(".//{*}sheet")}
        paths = {item.get("Id"): item.get("Target") for item in xml("_rels/workbook.xml.rels")}

        def rows(name):
            for row in xml(paths[sheets[name]]).findall(".//{*}row"):
                cells = {}
                for cell in row.findall("{*}c"):
                    col = cell.get("r").rstrip("0123456789")
                    raw = cell.findtext("{*}v")
                    cells[col] = strings[int(raw)] if cell.get("t") == "s" else raw
                yield cells

        revision = list(rows("Revision History"))[-1]
        check("revision", float(revision["B"]), 1.1)
        tables = {}
        for sheet, alphabet in [("F225", "ABCDEFGHJKLMNPR"), ("F256", "ABCDEFGHJKLMNPRT")]:
            header, *entries = list(rows(sheet))[2:]
            entries = [r for r in entries if any(r.values())]  # F256 ends with a styled blank row.
            check(sheet + " columns", [header[k] for k in "BCDHJ"],
                  ["Bank Number", "Pin Names", "Configuration Functions", "Clock Region",
                   "FBGA" + sheet[1:]])
            balls = {r["J"]: [r["C"], r["B"], r["H"], r["D"]] for r in entries}
            check(sheet + " ball count", len(entries), len(alphabet) ** 2)
            check(sheet + " grid", sorted(balls), sorted(letter + str(i)
                  for letter in alphabet for i in range(1, len(alphabet) + 1)))
            tables[sheet] = balls
    return tables


def validate(board, balls, lamp):
    check("part", board["part"], "Ti60F225C4")
    check("package", board["package"], "FBGA225")
    check("CDI20 phase", board["phase"], "user")
    check("J9", board["j9"], "5-6")
    check("millivolts", board["vccio_mv"], {"BANK1B": 1800, "BANK3B": 1200})
    clock, key, led = (board[k] for k in ("reference", "button_n", "led"))
    check("reference", [clock["pll"], clock["source"], clock["hz"]], ["PLL_TL0", "REFCLK0", 25_000_000])
    check("PLL boundary", board["pll"], dict(clk="CLKOUT0", hz=25_000_000,
                                              pll_locked="LOCKED", pll_rst_n="RSTN"))
    check("key active", key["active"], 0)
    check("key pull", key["pull"], "up")
    check("LED active", led["active"], 1)
    selected = dict(reference=clock["pin"], button_n=key["pin"], led=led[lamp])
    check("occupied", len(set(selected.values())), 3)
    check("25 MHz", balls.get(clock["pin"]), ["GPIOL_P_18_PLLIN0", "BANK1B", "L7", None])
    check("SW5", balls.get(key["pin"]), ["GPIOR_P_06_CDI20", "BANK3B", "R2", "CDI20"])
    output = {"D16": "GPIOR_P_07", "D17": "GPIOR_N_07"}[lamp]
    check(lamp, balls.get(led[lamp]), [output, "BANK3B", "R3", None])
    check("assignments", selected, dict(reference="B2", button_n="K13", led={"D16": "K14", "D17": "J14"}[lamp]))
    return selected


def review():
    tables = observe()
    balls = tables["F225"]
    audit = Audit()
    board = tomllib.loads((HERE / "board.toml").read_text())
    check("F256 K14", tables["F256"]["K14"], ["GPIOR_P_06_CDI20", "BANK3B", "R2", "CDI20"])
    check("B7", balls["B7"], ["GPIOT_P_06", "BANK2A", "T0", None])
    check("A7", balls["A7"], ["GPIOT_N_06", "BANK2A", "T0", None])
    missing = balls.copy()
    del missing["A7"]
    audit.reject("CK#", None, check, "CK#", missing.get("A7"), balls["A7"])
    check("CK#", balls.get("A7"), ["GPIOT_N_06", "BANK2A", "T0", None])

    normal = validate(board, balls, "D16")
    alternate = validate(board, balls, "D17")
    # Retain the F225 board and device ID, accidentally copy just one F256 row.
    audit.reject("D16", tables["F256"]["K14"], validate, board,
                 {**balls, "K14": tables["F256"]["K14"]}, "D16")
    for section, key, bad, field, actual in (
        ("", "part", "Ti60F225C3", "part", "Ti60F225C3"),
        ("", "package", "FBGA256", "package", "FBGA256"),
        ("", "phase", "configuration", "CDI20 phase", "configuration"),
        ("reference", "pin", "P2", "25 MHz", balls["P2"]),
        ("led", "D16", "J14", "D16", balls["J14"]),
        ("led", "D16", "K13", "occupied", 2),
        ("led", "active", 0, "LED active", 0),
        ("button_n", "pull", "none", "key pull", "none"),
        ("vccio_mv", "BANK3B", 1800, "millivolts", {"BANK1B": 1800, "BANK3B": 1800}),
    ):
        fault = deepcopy(board)
        node = fault[section] if section else fault
        node[key] = bad
        audit.reject(field, actual, validate, fault, balls, "D16")
    restored = validate(board, balls, "D16")
    check("revert", restored, normal)
    return dict(url=PINOUT, counts={name: len(rows) for name, rows in tables.items()},
                selected={k: balls[k] for k in ("B2", "K13", "K14", "J14", "B7", "A7")},
                edits=[normal, alternate, restored], rejected=audit.rejections)
