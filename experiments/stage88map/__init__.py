"""Inspect exact netmap comparison in isolated builds. No time claims from RSS samples."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = "5634fb9161176bcf95a9c45fca8aa7fd021a7d867f8fd2afb54bed45ebe3527c"
TRIAL = "6f3fbf28a61fcdf9684bba06e92952f04e8db068599e534ddc65c7255ef227b6"
FORMATS = ["gates", "rtlil", "sv", "v"]
OPTIONS = ["--verify-map", "netmap", *(arg for k in FORMATS for arg in ("--verify-" + k, k))]
SYSTEMS = {"r6c": "DmaSoc", "n4b": "ConvDmaSoc", "r8": "R8Top"}
PHASES = ["build", "decoded", "second_rtl", "rtlil", "gates", "compared",
          *("file_" + k for k in FORMATS)]
