"""Follow an edit in Capture through LSP, V1, netmap and an RTL waveform."""
from pathlib import Path
import shutil

from ..stage86projects import WORKSPACE

HERE = Path(__file__).resolve().parent
TOP = "Capture.xdl"
PACK = "Pack.xdl"
MEASURE = "measure/Measure.xdl"


def fixture(root):
    """Move the existing record concatenation into an editable, root-local module."""
    shutil.copytree(WORKSPACE, root, dirs_exist_ok=True)
    manifest = root / "xdl.toml"
    manifest.write_text(manifest.read_text().replace("[dependencies]", 'libs = ["Pack.xdl"]\n\n[dependencies]'))
    top = root / TOP
    top.write_text(top.read_text().replace(
        "let word = cat(number, cat(profile, sample))",
        "inst packet = Pack(number = number, profile = profile, sample = sample)"
    ).replace("data_in = word", "data_in = packet.word"))
    (root / PACK).write_text("""module Pack(in number: uint[8], in profile: uint[2], in sample: uint[8], out word: uint[18]) {
    drive word = cat(number, cat(profile, sample))
}
""")
