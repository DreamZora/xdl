"""Optional local verification of the upstream source set (never download at runtime)."""
from decimal import Decimal
import subprocess

from extensions.ice40.ram.arcs import DATABASE
from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest

ICE = "https://raw.githubusercontent.com/YosysHQ/icestorm/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/"
PNR = "https://raw.githubusercontent.com/YosysHQ/nextpnr/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/"
PDF = "https://www.latticesemi.com/api/document/download?id=49312"
FILES = {
    "hx.pdf": "4f79ef6843e84939a632790807752c64b3121b3942d1bfc6cc8ba2735462ed14",
    "timings_hx1k.txt": DATABASE,
    "timings.py": "e4f96b6a1a854bacac89affa2fae1b09b00d8d56bb9312e88e1205f2b5ab90d5",
    "arch.cc": "38b29034363b9fa23dc0b5db292a90d9523bb558e7a10b87a59149a846ec7926",
    "arch.h": "cce339de5924e1a0074e99d469e9f12fb187dded0defc2b227741e578f3137a0",
    "chipdb.py": "76cf8ac04652a21a9211b385b4414f8697dc49cc7a7dd0db9aadb1e2c8e152bf",
    "CMakeLists.txt": "7092b9bbf62a8bbad02c972a885f65fcfbc3a4e9d7235073511a4fccd8a447cb",
}
SPEC = dict(document="FPGA-DS-02029-4.3", page=34, table="4.26", part="iCE40HX1K",
            commercial_c=85, vcc_mv=1140, max_mhz=275, min_pulse_ps=880, max_skew_ps=727,
            io=dict(vccio_mv=2500, load_pf=0, pll=False, bank_skew_ps=696,
                    pio_register=dict(co_ps=5000, setup_ps=-230, hold_ps=1920)))


def sources():
    return {name: dict(url=PDF if name == "hx.pdf" else (ICE if name.startswith("timings") else PNR)+name,
                       sha256=value) for name, value in FILES.items()}


def verify(folder):
    """Check exact versions and repeat the table extraction on the original PDF."""
    for name, sha in FILES.items():
        require(digest(folder/name) == sha, f"source changed: {name}")
    page = subprocess.check_output(["pdftotext", "-layout", "-f", "34", "-l", "34",
                                    folder/"hx.pdf", "-"], timeout=20).decode()
    text = " ".join(page.split())
    require(all(x in text for x in ("Table 4.26.", SPEC["document"], "85 °C and 1.14 V",
                                    "LVCMOS 2.5, 0pf", "without PLL")), "different table conditions")
    rows = [line.split() for line in page.splitlines() if line.strip()]
    values = {}
    # pdftotext -layout places the HX1K values one line above each three-device label.
    for i, fields in enumerate(rows):
        name = fields[0]
        if name in ("fMAX_GBUF", "tW_GBUF"):
            data = fields[-3:]
        elif name in ("tSKEW_GBUF", "tSKEW_IO", "tCO", "tSU", "tH"):
            part, *data = rows[i-1]
            require(part == SPEC["part"], f"wrong row for {name}")
        else:
            continue
        low, high, unit = data
        expected = "MHz" if name == "fMAX_GBUF" else "ps" if "SKEW" in name else "ns"
        lower = name in ("tW_GBUF", "tSU", "tH")
        require(unit == expected and (high if lower else low) == "—" and name not in values,
                f"wrong interval for {name}")
        values[name] = Decimal((low if lower else high).replace("–", "-")) * (1000 if unit == "ns" else 1)
    pio = SPEC["io"]["pio_register"]
    require(values == dict(fMAX_GBUF=SPEC["max_mhz"], tW_GBUF=SPEC["min_pulse_ps"],
                           tSKEW_GBUF=SPEC["max_skew_ps"], tSKEW_IO=SPEC["io"]["bank_skew_ps"],
                           tCO=pio["co_ps"], tSU=pio["setup_ps"], tH=pio["hold_ps"]),
            "different Table 4.26 values")
