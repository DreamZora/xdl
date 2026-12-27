"""Deliberate failures and recovery on the same AudioMeter source tree."""
import re

from ..stage7a.runner import invoke
from .bench import (CHECKOUT, CLIP, MOVED, TRIAL, TRIAL_KEY, install, migrate,
                    observe, require)
from .syntax import BindingError


def exercise(base, program, style, entry, original, keys, case, vectors, expected):
    files = migrate(original, keys, style)
    diagnostics = {}
    root = base / "edits" / style

    def reject(label, variant, mapping, code, clue):
        work = root / label
        try:
            cmd, _ = install(work, entry, variant, mapping, style, program)
        except BindingError as err:
            raw = str(err)
            actual = "adapter"
        else:
            result = invoke(work, cmd, "--emit", "ir")
            raw = result.stderr
            match = re.search(r"\bE_[A-Z_]+\b", raw)
            require(result.returncode == 1 and not result.stdout and match, f"{label}: {raw}")
            actual = match[0]
        require(actual == code and clue in raw, f"{label}/{style}: {raw}")
        diagnostics[label] = [actual, raw.split(": ")[0]]

    def replay(label, variant, mapping):
        work = root / label
        cmd, ready = install(work, entry, variant, mapping, style, program)
        record = observe(work, cmd, ready, case, vectors)
        require(record == expected, f"{label}/{style}: {record} differs from {expected}")

    if style == "file":
        missing = files.copy()
        del missing[TRIAL]
        reject("missing", missing, keys, "E_IO", str(TRIAL))
    else:
        missing = keys.copy()
        del missing[TRIAL_KEY]
        reject("missing", files, missing, "E_IMPORT" if style == "native" else "adapter",
               TRIAL_KEY)

    if style != "file":
        # Same last segment, two different declarations, two public Channel modules.
        names = {"audio.proc": keys["board.Samples"], "alarm.proc": keys["board.Alerts"],
                 TRIAL_KEY: TRIAL}
        replay("same_last", migrate(original, names, style), names)

    if style == "native":
        single = {"Trial" if k == TRIAL_KEY else k: v for k, v in keys.items()}
        replay("single", migrate(original, single, style), single)
        provider = {CHECKOUT / p if TRIAL.parent in p.parents else p: text
                    for p, text in files.items()}
        reject("checkout_stale", provider, keys, "E_IO", str(TRIAL))
        replay("checkout", provider, {**keys, TRIAL_KEY: CHECKOUT / TRIAL})

    if style != "direct":
        collision = files.copy()
        old, new = {
            "file": ("import Alerts", "import Samples"),
            "rust": ("use board::Alerts", "use board::Alerts as Samples"),
            "zig": ("const Alerts", "const Samples"),
            "native": ("import board.Alerts", "import board.Alerts as Samples"),
        }[style]
        collision[entry] = files[entry].replace(old, new)
        reject("duplicate", collision, keys, "E_IMPORT" if style in ("file", "native")
               else "adapter", "Samples")

    private = files.copy()
    separator = "::" if style == "direct" else "."
    library = "Samples" + separator
    private[entry] = files[entry].replace(library + "Channel", library + "Clip")
    reject("private", private, keys, "E_VISIBILITY", "Clip")

    variant = files.copy()
    variant[MOVED] = variant.pop(CLIP)
    reject("stale", variant, keys, "E_IO", str(CLIP))
    catalog = keys["board.Samples"]
    variant[catalog] = files[catalog].replace("detail/Clip.xdl", "detail/deeper/Clip.xdl")
    if style == "file":
        reject("internal", variant, keys, "E_IO", str(MOVED))
        variant[MOVED] = files[CLIP].replace('from "../', 'from "../../')
    replay("repaired", variant, keys)
    return dict(repairs=1 + (variant[MOVED] != files[CLIP]), diagnostics=diagnostics)
