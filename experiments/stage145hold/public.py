"""Print the fixed public examples without making hidden data available to a solver."""
import json

from .oracle import window

if __name__ == "__main__":
    for row in window(public=True)[2]:
        print(json.dumps(row, separators=(",", ":")))
