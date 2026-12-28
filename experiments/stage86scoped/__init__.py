"""Second local-reuse trial. Keep temporary data within the project session."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATCH = HERE/"scoped.patch"
