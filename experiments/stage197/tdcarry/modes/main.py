"""The worker reports only counts and sanitized diagnostics."""
import json
from pathlib import Path
import sys

from variants import inputs


def main(action, summary):
    if action == "prepare":
        return inputs(summary)
    if action == "taps":
        from variants import taps
        return taps(summary)
    from predict import predictor
    import check as reference
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    if action == "train":
        from controls_check import train
        return train(summary, locate)
    fields = json.loads(Path("/controls.json").read_bytes())
    if action == "residual":
        from taps_check import residual
        return residual(summary, locate, fields)
    if action == "e7":
        from e7_check import check_e7
        return check_e7(summary, locate, fields)
    if action == "verify":
        from controls_check import verify
        return verify(summary, locate, fields)
    from projection_check import model, audit
    return (model if action == "model" else audit)(summary, locate, fields)


if __name__ == "__main__":
    summary = {}
    try:
        main(sys.argv[1], summary)
    finally:
        print(json.dumps(summary, indent=2))
