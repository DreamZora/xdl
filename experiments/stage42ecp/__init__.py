"""Revisit the exact ECP5 mappings with an unsupported block RAM in stage 39b."""
import json
from pathlib import Path

from ..stage39ecp import HERE as OLD

HERE = Path(__file__).resolve().parent
ARCHIVE = json.loads((OLD/"result.json").read_bytes())
CASES = {(r["depth"], r["variant"]): r for r in ARCHIVE["cases"]
         if r["native"]["model"] == "blackbox"}
