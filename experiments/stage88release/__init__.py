"""Compare static RC2 and the isolated 88b patch, without changing either release."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
REV = "4332b874a9a8b9724f97278b780ccf854312d108464c30277e9e77d2f0190d11"
STATIC = "d3f70c13a2e76ab85630cdb56ab18d46b273fb8967235b4464258d97619c4168"
TRIAL = "937b7c151028fc841d321a50acf7ade028c00c26cc7b23cc82b661785d767088"
OUTPUTS = {"netmap": ("sv", "v", "rtlil", "gates"), "map": ("sv", "v")}
EXTRA = {"netmap": ("verify", "reordered", "tables", "broken-gates"),
         "map": ("verify", "reordered")}


def flags(mapping, mode):
    selected = {"reordered": mapping + ".new", "older": "older", "tables": "tables",
                "both": "tables", "duplicate": mapping + ".duplicate",
                "depth": mapping + ".depth"}.get(mode, mapping)
    return ["--verify-map", selected,
            *(arg for fmt in sorted(OUTPUTS[mapping]) for arg in ("--verify-" + fmt, fmt))]


def groups(mapping):
    return dict(delivery=(*OUTPUTS[mapping], mapping, "verify"), emit=(mapping,),
                **{mode: (mode,) for mode in EXTRA[mapping]})
