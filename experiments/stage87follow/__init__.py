"""Mixed replay using exactly the selected 86f static binary and previous 87e inputs."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILD = HERE.parent / "stage86first"
CONTROLS = HERE / "controls.json.gz"
EDITS = BUILD / "results/cpu12.json.gz"
