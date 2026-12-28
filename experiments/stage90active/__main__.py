"""Review the deployed editor's two active replays and paired LSP windows."""
import argparse
import json
from pathlib import Path

from . import HERE, review


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, default=HERE)
    print(json.dumps(review(parser.parse_args().directory), indent=2))
