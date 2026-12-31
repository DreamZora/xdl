"""First mismatches fixed from directed transactions before running the new compiler."""


def mutations(case, variant):
    native = variant.startswith("native")
    top = case.name+".xum"
    src = "src.valid" if native else "src_valid"
    saved = f"next status_q = (ready & {src})"
    updates = {"stall": (top, saved, f"next status_q = {src}", (3, "after", "dst_status", 2, 1))}
    if case.key == "PatchRange_N9":
        return updates | {
            "layout": (top, "pack(span)" if native else "cat(lo8, hi8)",
                       "cat(span.bright, span.dark)" if native else "cat(hi8, lo8)",
                       (2, "after", "dst_data", 255, 65280)),
            "threshold": (top, "delta < 32", "delta <= 32", (6, "after", "dst_status", 2, 1)),
        }
    if case.key == "ClaimSet_N8":
        updates["classification"] = (top, "Load.Single : Load.Contended" if native else "0 ? 1 : 2",
                                     "Load.Single : Load.Single" if native else "0 ? 1 : 1",
                                     (2, "after", "dst_status", 2, 1))
        if not variant.endswith("compact"):
            updates["priority"] = (top, "prefer(first[i - 1], active[i])" if native else
                                   "first6 != 0 ? first6 : active7",
                                   "prefer(active[i], first[i - 1])" if native else
                                   "active7 != 0 ? active7 : first6",
                                   (2, "after", "dst_data", 510, 32895))
        return updates
    return {}


INVALID = {
    "same-width": ("PatchRange", "reg status_q: Contrast", "reg status_q: uint[2]"),
    "missing": ("PatchRange", ", bright = hi[N - 1]", ""),
    "unpacked": ("PatchRange", "pack(span)", "span"),
    "variant": ("PatchRange", "Contrast.Gentle", "Contrast.Gradual"),
    "argument": ("PatchRange", "larger(hi[i - 1], pixel[i])", "larger(hi[i - 1], occupied)"),
    "direction": ("ClaimSet", "sink src", "source src"),
    "index": ("ClaimSet", "let picked = first[N - 1]", "let picked = first[N]"),
    "duplicate": ("ClaimSet", "remaining = eligible ^ picked", "winner = eligible ^ picked"),
}
