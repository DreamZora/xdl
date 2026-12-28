"""V1 counter diagnostic. Each counter request must match the RC2 acceptance workload."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMMITS = {
    "base": "ef9672ee2ea4bc830055faf1f48d13fc9f275b70bc3a4a0076bc79f4e9865007",
    "test": "4332b874a9a8b9724f97278b780ccf854312d108464c30277e9e77d2f0190d11",
}
PHASES = ("load", "model", "decode", "validate", "step", "compare", "encode",
          "collect", "frame", "raw", "send")
