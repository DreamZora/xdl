"""First differences of independent one-edit failures on the interpreter."""
from types import SimpleNamespace

from ...baselines.runner import check_fault
from ...stage5.runner import edit
from ...stage7a.runner import invoke

FAULTS = {
    "stride": ("triple +% 6", "triple +% 5", (309, "after", "a_word", 2660563527, 1586821703)),
    "advance_stalled": ("offer & layer.ready_in", "offer & 1", (310, "after", "beat_valid", 1, 0)),
    "bad_lane": ("m >= 35 ? 0", "m >= 36 ? 0", (1971, "after", "a_word", 1562176, 286774848)),
    "early": ("drive finished = layer.finished", "drive finished = layer.finished | layer.last",
              (2250, "after", "finished", 0, 1)),
    "storage": ("cat(layer.out_sum, layer.out_value)", "cat(layer.out_sum, layer.out_value ^ 1)",
                (2251, "after", "value", 219, 218)),
}


def check(work, cmd, rows):
    path = work / cmd[1]
    text = path.read_text()
    observed = {}
    try:
        for name, (old, new, signature) in FAULTS.items():
            path.write_text(edit(text, old, new))
            proc = invoke(work, cmd, "--sim", "vectors.jsonl", "--engine", "interpreter",
                          "--batch-size", "64", timeout=120)
            location = check_fault(proc, cmd, SimpleNamespace(vectors=rows), signature)
            observed[name] = dict(edit_line=text[:text.index(old)].count("\n")+1,
                                  diagnostic=location, first_difference=list(signature))
    finally:
        path.write_text(text)
    return observed
