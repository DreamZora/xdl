"""Print the required evidence inventory without claiming candidate acceptance."""
import json

from . import audit

if __name__ == "__main__":
    print(json.dumps(audit(), ensure_ascii=False, sort_keys=True, indent=2))
