"""Select the hard product or the explicit gate-only control."""
from pathlib import Path

from xumi_tools.mapping.__main__ import main as mapping


if __name__ == "__main__":
    raise SystemExit(mapping(target=Path(__file__).with_name("up5k.toml"), required="product"))
