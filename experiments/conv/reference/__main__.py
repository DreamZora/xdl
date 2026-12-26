"""Emit the N3 numerical reference manifest."""
import json

from .report import report

if __name__ == "__main__":
    print(json.dumps(report(), sort_keys=True, indent=2))
