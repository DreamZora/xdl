"""Local reuse of combinational dependency summaries on unchanged definitions."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATCH = HERE / 'cones.patch'
CHANGES = ('src/project.rs', 'src/project/connections.rs')
