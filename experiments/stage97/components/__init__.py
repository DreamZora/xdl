"""Stage 97 isolated Xumi sources and replay of real imported components."""
from pathlib import Path
import subprocess

from ...stage78lang import require

HERE = Path(__file__).resolve().parent
LIB = HERE / "lib"
ROOT = HERE.parents[2]
BASE = ROOT / "experiments/stdlib"
FORMATS = {"sv": "read_verilog -sv", "v": "read_verilog", "rtlil": "read_rtlil", "gates": "read_rtlil"}


def migrate_snapshot(root):
    """Adapt only the source names and library index paths in an extracted Git copy."""
    for source in root.rglob("*.xdl"):
        text = source.read_bytes()
        source.rename(source.with_suffix(".xum"))
        if b'.xdl"' in text:
            source.with_suffix(".xum").write_bytes(text.replace(b'.xdl"', b'.xum"'))


def compile_xumi(work, *cmd, error=None):
    result = subprocess.run(cmd, cwd=work, text=True, capture_output=True, timeout=90)
    if error:
        require(result.returncode == 1 and error in result.stderr, (cmd, result.stderr))
        return result.stderr
    require(result.returncode == 0 and all("NOTICE N_UNVERIFIED_PARAMS:" in line
                                         for line in result.stderr.splitlines()), (cmd, result.stderr))
    return result.stdout
