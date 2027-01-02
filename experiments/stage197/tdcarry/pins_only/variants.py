"""Expose isolated single changes in addition to the original user design."""
import json

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdpins.compare import run
from ..joint import REVISION


def samples(text, original):
    def replace(before, after):
        require(text.count(before) == 1, before)
        return text.replace(before, after)
    yield "conditional", replace("next lit = tick ^ lit", "next lit = tick ? !lit : lit")
    yield "one_copy", text.replace("        reg pad: bit = 0\n", "").replace(
        "        next pad = tick ? !lit : pad\n", "").replace("drive led = pad", "drive led = lit")
    yield "comparison", text[:text.index("        let nibble")] + (
        "        let tick = count == 5_999_999\n" + text[text.index("        // For KEY"):])
    yield "word_clear", text[:text.index("        // For KEY")] + (
        "        next count = tick ? 0 : increment\n" + text[text.index("        next lit"):])
    yield "original", original
    yield "restored", text


def variants(args):
    from pathlib import Path
    here = Path(__file__).resolve().parent
    for source in (args.kit, args.production):
        require((source/"revision.txt").read_text().strip() == REVISION, "revision")
    exe = (args.kit/"xumi").resolve(strict=True)
    pack = (args.production/"three/pack").resolve(strict=True)
    pins = (args.prepared/"data/base.json").resolve(strict=True)
    source = (here/"divider.xum").read_text()
    original = (here.parents[2]/"stage194/eg4/yadan_blink.xum").read_text()
    results = {}
    for label, snippet in samples(source, original):
        root = args.out/label
        root.mkdir()
        name = "yadan_blink.xum" if label == "original" else "divider.xum"
        save_report(root/name, snippet)
        proc = run(["--bind", root, "/work", "--ro-bind", exe, "/xumi", *libs([exe]),
                    "--ro-bind", pack, "/part", "--ro-bind", pins, "/pins.json",
                    "--chdir", "/work", "/xumi", "implement", name, "--pins", "/pins.json",
                    "--device-data", "/part", "--seed", "1", "--out", "delivery"], root/"implement.log")
        if proc.returncode:
            require(proc.returncode == 1 and proc.stderr.startswith("E_IMPLEMENT:") and
                    not (root/"delivery").exists() and label != "restored", label)
            results[label] = dict(status="E_IMPLEMENT", budget="budget exhausted" in proc.stderr,
                                  control_pin_candidate="control-pins" in proc.stderr)
        else:
            report = json.loads(proc.stdout)
            require(report["implementation"] == "native", label)
            results[label] = dict(status="delivered", mapping=report["mapping"])
    save_report(args.out/"revision.txt", REVISION+"\n")
    save_report(args.out/"status.json", json.dumps(results, indent=2)+"\n")
