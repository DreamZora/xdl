"""Select HX1K single-block memory mapping or the explicit logic control."""
from pathlib import Path

from xumi_tools.mapping.__main__ import main as mapping


if __name__ == "__main__":
    raise SystemExit(mapping(target=Path(__file__).with_name("hx1k.toml"), required="ram"))
