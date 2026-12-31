"""One hardware fault per Xumi edit. Transform only the pristine design."""

FAULTS = {
    "double": ("cat(choose_b, !choose_b)", "req"),
    "orphan": ("cat(choose_b, !choose_b)", "cat(!choose_b, choose_b)"),
    "swap": ("choose_b ? b : a", "choose_b ? a : b"),
    "lost": ("valid_in = pending", "valid_in = pending & !(ro & choose_b)"),
    "stall": ("ready_out = ro", "ready_out = pending"),
    "early": ("drive vo = slot.valid_out", "drive vo = slot.valid_out | pending"),
    "late": ("drive vo = slot.valid_out", "drive vo = delayed"),
    "duplicate": ("drive vo = slot.valid_out", "drive vo = delayed | slot.valid_out"),
    "timeout": ("drive vo = slot.valid_out", "drive vo = slot.valid_out & (!ro | pending)"),
    "reset": ("reg full: bit = 0", "reg full: bit = 1"),
    "rotate": ("admitted ? !choose_b", "pending ? !choose_b"),
}


def apply(source, name):
    old, new = FAULTS[name]
    if source.count(old) != 1:
        raise ValueError(f"missing or ambiguous edit for {name}")
    if name in ("late", "duplicate"):
        source = source.replace("reg favor_b:", "reg delayed: bit = 0\n        reg favor_b:")
        source = source.replace("next favor_b =", "next delayed = slot.valid_out\n        next favor_b =")
    return source.replace(old, new)
